import json
import pandas as pd
import sqlite3
import os
import re
import configparser
import logging
from datetime import datetime
from django.conf import settings
from .models import TransferJob

logger = logging.getLogger(__name__)

try:
    import psycopg2  # Optional: only if you plan to use PostgreSQL
except ImportError:
    psycopg2 = None


class DataTransferService:
    def __init__(self, job_id):
        self.job = TransferJob.objects.get(id=job_id)
        self.db_conf = self._load_db_config()

    # -----------------------------
    # External DB config (db_config.ini)
    # -----------------------------
    def _load_db_config(self):
        """
        Load DB connection info from <BASE_DIR>/db_config.ini.
        Fallback to default sqlite if not provided.
        """
        cfg = configparser.ConfigParser()
        ini_path = os.path.join(settings.BASE_DIR, "db_config.ini")
        if os.path.exists(ini_path):
            cfg.read(ini_path)
            if "database" in cfg:
                return cfg["database"]

        # fallback to default sqlite
        return {
            "ENGINE": "sqlite",
            "NAME": os.path.join(settings.BASE_DIR, "db.sqlite3"),
        }

    def _get_connection(self):
        engine = self.db_conf.get("ENGINE", "sqlite").lower()

        if engine == "sqlite":
            db_path = self.db_conf.get(
                "NAME", os.path.join(settings.BASE_DIR, "db.sqlite3")
            )
            return sqlite3.connect(db_path)

        if engine == "postgresql":
            if psycopg2 is None:
                raise ImportError("psycopg2 not installed; cannot use PostgreSQL")
            return psycopg2.connect(
                host=self.db_conf.get("HOST", "localhost"),
                port=self.db_conf.get("PORT", "5432"),
                user=self.db_conf.get("USER"),
                password=self.db_conf.get("PASSWORD"),
                dbname=self.db_conf.get("NAME"),
            )

        raise ValueError(f"Unsupported DB engine: {engine}")

    # -----------------------------
    # Pipeline entry points
    # -----------------------------
    def run_extraction(self):
        """
        Full pipeline for a job: load config -> build df -> save CSV.
        """
        try:
            self.job.status = "processing"
            self.job.error_message = None
            self.job.save()
            logger.info("Starting job %s", self.job.id)

            config = self._load_config()
            df = self._build_dataframe_for_config(config)

            if df.empty:
                raise ValueError(
                    "Extracted dataframe is empty. Check tables/filters/mappings."
                )

            output_path = self._save_output(df)

            self.job.status = "completed"
            self.job.output_file = output_path
            self.job.completed_at = datetime.now()
            self.job.save()
            logger.info("Job %s completed -> %s", self.job.id, output_path)
            return True

        except Exception as e:
            logger.exception("Job %s failed", self.job.id)
            self.job.status = "failed"
            self.job.error_message = str(e)
            self.job.save()
            return False

    def preview_dataframe(self, limit=20):
        """
        Build the final dataframe like run_extraction, but just return head(limit).
        """
        config = self._load_config()
        df = self._build_dataframe_for_config(config)
        return df.head(limit)

    def _load_config(self):
        with open(self.job.config_file.path, "r") as f:
            return json.load(f)

    # -----------------------------
    # Build final dataframe (shared by run/preview)
    # -----------------------------
    def _build_dataframe_for_config(self, config):
        """
        Steps:
          1) Extract only needed columns (based on mappings + derived column deps)
          2) Add derived columns (expressions use source column names)
          3) Apply mappings (supports qualified and unqualified)
          4) Reduce to mapped + derived columns only, in the order provided
        """
        df = self._extract_needed_columns(config)
        df = self._add_derived_columns_before_mapping(
            df, config.get("derived_columns", {})
        )
        df = self._apply_mappings(df, config.get("mappings", {}))
        # Keep only mapped + derived columns (and preserve mapping order)
        final_cols = list(config.get("mappings", {}).values()) + list(
            config.get("derived_columns", {}).keys()
        )
        final_cols = [c for c in final_cols if c in df.columns]
        if final_cols:
            df = df[final_cols]
        return df

    # -----------------------------
    # SQL building / extraction
    # -----------------------------
    def _extract_needed_columns(self, config):
        """
        Extract only columns required by mappings + derived expressions.
        If no mappings/derived, selects '*'.
        Supports single table or multi-table with joins.
        """
        tables = config.get("tables", [])
        joins = config.get("joins", [])
        filters = config.get("filters", {})  # {"table.col": "value", "other": ...}

        if not tables:
            raise ValueError("Config must include at least one table.")

        # Collect required source columns from mappings and derived expressions
        required_cols = self._collect_required_source_columns(config)

        # Build SELECT clause
        select_clause, needs_qualification = self._build_select_clause(
            tables, required_cols
        )

        # Build FROM/JOIN
        from_join_clause = self._build_from_join_clause(tables, joins)

        # Build WHERE + params
        where_clause, params = self._build_where_clause(filters, tables)

        query = f"SELECT {select_clause} {from_join_clause} {where_clause}".strip()
        logger.debug("SQL: %s | params: %s", query, params)

        conn = self._get_connection()
        try:
            df = pd.read_sql_query(query, conn, params=params)
        finally:
            conn.close()

        return df

    def _collect_required_source_columns(self, config):
        """
        Return a list of source column names to pull from the DB.
        Includes mapping keys plus any columns referenced in derived expressions.
        Safely ignores literal strings, numbers, and operators.
        """
        required = []

        # Add all mapping keys
        for src in config.get("mappings", {}).keys():
            if src not in required:
                required.append(src)

        # Process derived columns
        derived = config.get("derived_columns", {})
        token_pattern = re.compile(r"[A-Za-z_][\w\.]*")
        for expr in derived.values():
            for tok in token_pattern.findall(expr):
                # Only include token if it contains a dot (table.col) or exists in mapping keys
                if "." in tok or tok in config.get("mappings", {}):
                    if tok not in required:
                        required.append(tok)

        return required

        return required

    def _build_select_clause(self, tables, required_cols):
        """
        Build SELECT clause safely.
        - Only includes columns returned by _collect_required_source_columns (real columns).
        - Aliases columns for predictable dataframe names.
        - Handles single-table unqualified columns.
        - Multi-table requires fully qualified column names.
        """
        if not required_cols:
            return "*", False

        select_parts = []
        multi_table = len(tables) > 1
        base_table = tables[0]

        for col in required_cols:
            # If column is qualified, use as is
            if "." in col:
                table_name, col_name = col.split(".", 1)
                if table_name not in tables:
                    raise ValueError(
                        f"Derived column reference '{col}' uses unknown table '{table_name}'."
                    )
                select_parts.append(
                    f'{table_name}.{col_name} AS "{table_name}.{col_name}"'
                )
            else:
                # Single table -> allow unqualified
                if multi_table:
                    raise ValueError(
                        f"Unqualified column '{col}' with multiple tables. "
                        "Please use fully-qualified name 'table.col'."
                    )
                select_parts.append(f'{base_table}.{col} AS "{col}"')

        return ", ".join(select_parts), True

    def _build_from_join_clause(self, tables, joins):
        if not tables:
            raise ValueError("No tables specified")

        clause = f"FROM {tables[0]}"
        joined = set([tables[0]])

        for j in joins or []:
            left = j.get("left")
            right = j.get("right")
            if not left or not right or "." not in left or "." not in right:
                raise ValueError(
                    "Each join must specify 'left' and 'right' as 'table.col'"
                )

            left_table = left.split(".", 1)[0]
            right_table = right.split(".", 1)[0]
            join_type = (j.get("type") or "INNER").upper().strip()

            # Join the 'other' table if not joined yet
            if right_table not in joined and right_table in tables:
                clause += f" {join_type} JOIN {right_table} ON {left} = {right}"
                joined.add(right_table)
            elif left_table not in joined and left_table in tables:
                clause += f" {join_type} JOIN {left_table} ON {left} = {right}"
                joined.add(left_table)
            else:
                # Already joined; skip silently
                pass

        return clause

    def _build_where_clause(self, filters, tables):
        """
        Build WHERE with params; supports both qualified and (for single table) unqualified keys.
        filters example: {"table1.run_type": "qc", "date": "2024-01-01"}
        """
        if not filters:
            return "", []

        multi = len(tables) > 1
        base_table = tables[0]
        conditions = []
        params = []

        for key, val in filters.items():
            if "." in key:
                conditions.append(f"{key} = %s")
                params.append(val)
            else:
                if multi:
                    raise ValueError(
                        f"Filter '{key}' is ambiguous with multiple tables. "
                        "Use qualified form 'table.col'."
                    )
                conditions.append(f"{base_table}.{key} = %s")
                params.append(val)

        where = "WHERE " + " AND ".join(conditions)
        # For sqlite param style uses '?', for psycopg2 uses '%s' -> we normalize:
        engine = self.db_conf.get("ENGINE", "sqlite").lower()
        if engine == "sqlite":
            where = where.replace("%s", "?")

        return " " + where, params

    # -----------------------------
    # Derived, mapping, save
    # -----------------------------
    def _add_derived_columns_before_mapping(self, df, derived_columns):
        """
        Safely evaluate derived expressions BEFORE applying mappings.
        Handles multiple operators (+, -, *, /) and literal strings.
        Converts qualified column names (table.col) into safe variable names.
        """
        if not derived_columns:
            return df

        # Build safe env: replace dots with underscores
        env = {col.replace(".", "_"): df[col] for col in df.columns}

        for out_col, expression in derived_columns.items():
            try:
                if isinstance(expression, str):
                    # Replace all qualified column names with safe variable names
                    expr_safe = expression
                    for col in df.columns:
                        expr_safe = re.sub(
                            r"\b{}\b".format(re.escape(col)),
                            col.replace(".", "_"),
                            expr_safe,
                        )

                    # Evaluate safely
                    df[out_col] = eval(expr_safe, {"__builtins__": {}}, env)
                else:
                    df[out_col] = expression
            except Exception as e:
                df[out_col] = f"Error: {e}"

        return df

    def _apply_mappings(self, df, mappings):
        """
        Supports qualified ('table.col') and unqualified ('col').
        Unqualified is only allowed if it matches exactly one column suffix in df.
        """
        if not mappings:
            return df

        rename_map = {}
        cols = list(df.columns)

        for src, dest in mappings.items():
            if src in cols:
                rename_map[src] = dest
                continue

            # try suffix match: 'date' -> matches 'table1.date'
            suffix_matches = [c for c in cols if c.endswith(f".{src}")]
            if len(suffix_matches) == 1:
                rename_map[suffix_matches[0]] = dest
            elif len(suffix_matches) > 1:
                raise ValueError(
                    f"Ambiguous mapping for '{src}'. Matches found: {suffix_matches}. "
                    "Please use fully-qualified names (table.col)."
                )
            else:
                # also try direct unqualified in single-table select
                if src in cols:
                    rename_map[src] = dest
                else:
                    raise ValueError(
                        f"Column '{src}' not found in extracted data. Available: {cols}"
                    )

        return df.rename(columns=rename_map)

    def _save_output(self, df):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"transfer_{self.job.id}_{timestamp}.csv"
        output_path = os.path.join(settings.MEDIA_ROOT, "output", filename)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        df.to_csv(output_path, index=False)
        return f"output/{filename}"

    def _apply_pivot(self, df: pd.DataFrame, config: dict) -> pd.DataFrame:
        pivot_cfg = config.get("pivot")
        if not pivot_cfg:
            return df  # nothing to do

        index_cols = pivot_cfg.get("index", [])
        columns_col = pivot_cfg.get("columns")
        values_col = pivot_cfg.get("values")
        aggfunc = pivot_cfg.get("aggfunc", "first")

        if not columns_col or not values_col:
            raise ValueError("Pivot config must include 'columns' and 'values'")

        # Ensure the pivot columns exist in the DataFrame
        missing = [
            c for c in index_cols + [columns_col, values_col] if c not in df.columns
        ]
        if missing:
            raise ValueError(f"Missing required columns for pivot: {missing}")

        # Perform the pivot
        df_pivot = df.pivot_table(
            index=index_cols, columns=columns_col, values=values_col, aggfunc=aggfunc
        ).reset_index()

        # Flatten MultiIndex column names if necessary
        if isinstance(df_pivot.columns, pd.MultiIndex):
            df_pivot.columns = [
                "_".join([str(c) for c in col if c]) for col in df_pivot.columns.values
            ]

        return df_pivot
