import ast
import json
import numpy as np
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
    def _build_dataframe_for_config(self, config: dict) -> pd.DataFrame:
        """
        Build dataframe for given config.

        Order (robust):
        1) Extract base rows/cols from DB (joins + filters)
        2) Apply mappings (rename to friendly names)
        3) Apply pivot (now columns may be generated/renamed)
        4) Apply derived columns (can reference mapped + pivoted names)
        5) Apply final_columns (order + whitelist)
        """
        # 1) extract
        df = self._extract_needed_columns(config)
        if df.empty:
            return df

        # 2) mappings first (so we can reference friendly names later)
        df = self._apply_mappings(df, config)

        # 3) pivot (optional)
        df = self._apply_pivot(df, config)

        # 4. Derived columns AFTER mapping & pivot (use [Col] / [[Der]])
        df = self._add_derived_columns(df, config.get("derived_columns", {}))

        # 5) final schema
        df = self._apply_final_columns(df, config)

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
    def _add_derived_columns(self, df: pd.DataFrame, derived: dict) -> pd.DataFrame:
        """
        Evaluate derived columns AFTER mapping & pivot.
        Syntax in config:
        [ColName]     -> mapped/pivoted column
        [[DerName]]   -> another derived column computed earlier in the dict
        'literal'     -> string literal
        123 or 12.3   -> numeric literal

        Rules:
        - '+' is numeric addition unless the sub-expression contains any string literal;
            if so, '+' becomes string concatenation for that sub-expression.
        - '*', '-', '/', '//', '%', '**' are numeric-only (return "" on non-numeric).
        - Comparisons (<, <=, >, >=, ==, !=) work; numeric if both sides numeric-coercible,
            else string comparison; on error -> "".
        - Boolean ops (and/or) and parentheses are supported.
        - Any row-level error -> "" for that row.
        """
        if not derived:
            return df

        # --- helpers ------------------------------------------------------------
        def _to_num_or_none(x):
            if x is None:
                return None
            if isinstance(x, (int, float, np.number)) and not pd.isna(x):
                return float(x)
            if isinstance(x, str):
                s = x.strip()
                if s == "":
                    return None
                try:
                    return float(s)
                except Exception:
                    return None
            # try generic float conversion
            try:
                return float(x)
            except Exception:
                return None

        def _is_blank(x):
            return x is None or (isinstance(x, float) and pd.isna(x))

        def _as_str(x):
            if _is_blank(x):
                return ""
            return str(x)

        # Numeric ops: return "" if either side not numeric
        def _num_add(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None:
                return ""
            return a_n + b_n

        def _num_sub(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None:
                return ""
            return a_n - b_n

        def _num_mul(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None:
                return ""
            return a_n * b_n

        def _num_div(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None or b_n == 0:
                return ""
            return a_n / b_n

        def _num_floordiv(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None or b_n == 0:
                return ""
            return a_n // b_n

        def _num_mod(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None or b_n == 0:
                return ""
            return a_n % b_n

        def _num_pow(a, b):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            if a_n is None or b_n is None:
                return ""
            try:
                return a_n**b_n
            except Exception:
                return ""

        def _cmp(a, b, op):
            a_n, b_n = _to_num_or_none(a), _to_num_or_none(b)
            try:
                if a_n is not None and b_n is not None:
                    a_v, b_v = a_n, b_n
                else:
                    a_v, b_v = _as_str(a), _as_str(b)
                if op == "==":
                    return a_v == b_v
                if op == "!=":
                    return a_v != b_v
                if op == "<":
                    return a_v < b_v
                if op == "<=":
                    return a_v <= b_v
                if op == ">":
                    return a_v > b_v
                if op == ">=":
                    return a_v >= b_v
            except Exception:
                return ""
            return ""

        # Detect if a subtree contains any string literal
        def _subtree_has_str_literal(node):
            for n in ast.walk(node):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    return True
            return False

        # Pre-translate placeholders to function calls we handle in the evaluator
        def _preprocess(expr: str) -> str:
            s = str(expr)
            # [[Der]] first to avoid double-hit
            s = re.sub(r"\[\[([^\[\]]+)\]\]", lambda m: f'_DER("{m.group(1)}")', s)
            s = re.sub(r"\[([^\[\]]+)\]", lambda m: f'_COL("{m.group(1)}")', s)
            return s

        ALLOWED_BOOL = (ast.And, ast.Or)
        ALLOWED_CMPS = {
            ast.Eq: "==",
            ast.NotEq: "!=",
            ast.Lt: "<",
            ast.LtE: "<=",
            ast.Gt: ">",
            ast.GtE: ">=",
        }
        ALLOWED_BIN = (
            ast.Add,
            ast.Sub,
            ast.Mult,
            ast.Div,
            ast.FloorDiv,
            ast.Mod,
            ast.Pow,
        )

        def _eval_node(node, row):
            if isinstance(node, ast.Expression):
                return _eval_node(node.body, row)

            if isinstance(node, ast.Constant):
                return node.value

            if isinstance(node, ast.Name):
                # Disallow bare names
                raise ValueError("Unsupported token in derived expression.")

            if isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Name):
                    raise ValueError("Unsupported function in derived expression.")
                fname = node.func.id
                if fname == "_COL":
                    if len(node.args) != 1:
                        return ""
                    key = _eval_node(node.args[0], row)
                    return row.get(key, None)
                if fname == "_DER":
                    if len(node.args) != 1:
                        return ""
                    key = _eval_node(node.args[0], row)
                    return row.get(key, None)
                # (Optional) allow minimal functions like abs(), round()
                if fname in {"abs", "round"}:
                    args = [_eval_node(a, row) for a in node.args]
                    try:
                        return getattr(__builtins__, fname)(*_to_safe_fn_args(args))
                    except Exception:
                        return ""
                raise ValueError(f"Function '{fname}' not allowed.")

            if isinstance(node, ast.UnaryOp):
                val = _eval_node(node.operand, row)
                if isinstance(node.op, ast.UAdd):
                    n = _to_num_or_none(val)
                    return n if n is not None else ""
                if isinstance(node.op, ast.USub):
                    n = _to_num_or_none(val)
                    return -n if n is not None else ""
                return ""

            if isinstance(node, ast.BoolOp) and isinstance(node.op, ALLOWED_BOOL):
                if isinstance(node.op, ast.And):
                    for v in node.values:
                        if not bool(_eval_node(v, row)):
                            return False
                    return True
                if isinstance(node.op, ast.Or):
                    for v in node.values:
                        if bool(_eval_node(v, row)):
                            return True
                    return False

            if isinstance(node, ast.Compare):
                left_val = _eval_node(node.left, row)
                cur = left_val
                for op, comp in zip(node.ops, node.comparators):
                    right_val = _eval_node(comp, row)
                    op_str = ALLOWED_CMPS.get(type(op))
                    if op_str is None:
                        return ""
                    res = _cmp(cur, right_val, op_str)
                    if res == "":
                        return ""
                    if not res:
                        return False
                    cur = right_val
                return True

            if isinstance(node, ast.BinOp) and isinstance(node.op, ALLOWED_BIN):
                left = _eval_node(node.left, row)
                right = _eval_node(node.right, row)

                if isinstance(node.op, ast.Add):
                    # Try numeric addition first
                    result = _num_add(left, right)
                    if result != "":
                        return result

                    # If not numeric, concatenate as strings
                    return _as_str(left) + _as_str(right)

                if isinstance(node.op, ast.Sub):
                    return _num_sub(left, right)
                if isinstance(node.op, ast.Mult):
                    return _num_mul(left, right)
                if isinstance(node.op, ast.Div):
                    return _num_div(left, right)
                if isinstance(node.op, ast.FloorDiv):
                    return _num_floordiv(left, right)
                if isinstance(node.op, ast.Mod):
                    return _num_mod(left, right)
                if isinstance(node.op, ast.Pow):
                    return _num_pow(left, right)

            # Anything else -> unsupported -> blank
            return ""

        def _to_safe_fn_args(args):
            # For abs/round basic safety: try numeric, else blank
            out = []
            for a in args:
                n = _to_num_or_none(a)
                out.append(0 if n is None else n)
            return out

        # --- evaluation loop over rows -----------------------------------------
        for out_col, raw_expr in derived.items():
            pre = _preprocess(str(raw_expr))
            try:
                tree = ast.parse(pre, mode="eval")
            except Exception as e:
                raise ValueError(
                    f"Invalid derived expression for '{out_col}': {raw_expr} ({e})"
                )

            def eval_row(row):
                try:
                    return _eval_node(tree, row)
                except Exception:
                    return ""

            df[out_col] = df.apply(eval_row, axis=1)

        return df

    def _apply_mappings(self, df: pd.DataFrame, config: dict) -> pd.DataFrame:
        """
        Apply mappings from config to dataframe.
        Renames DB-qualified columns (table.col) into friendly names.
        """
        mappings = config.get("mappings", {})
        if not mappings:
            return df

        rename_map = {}
        for source, target in mappings.items():
            if source in df.columns:
                rename_map[source] = target
            else:
                # Be graceful: don’t break if mapping is missing
                available = ", ".join(df.columns)
                raise ValueError(
                    f"Column '{source}' not found in extracted data. "
                    f"Available: [{available}]"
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
            return df

        index = pivot_cfg.get("index", [])
        columns = pivot_cfg.get("columns")
        values = pivot_cfg.get("values")
        aggfunc = pivot_cfg.get("aggfunc", "first")

        required = set(index + [columns, values])
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"Missing required columns for pivot: {missing}")

        df_pivot = df.pivot_table(
            index=index, columns=columns, values=values, aggfunc=aggfunc
        ).reset_index()

        if isinstance(df_pivot.columns, pd.MultiIndex):
            df_pivot.columns = [
                "_".join([str(c) for c in col if c]) for col in df_pivot.columns.values
            ]
        else:
            df_pivot.columns = [str(c) for c in df_pivot.columns]

        pivot_mappings = config.get("pivot_mappings", {})
        if pivot_mappings:
            df_pivot = df_pivot.rename(columns=pivot_mappings)

        return df_pivot

    def _apply_final_columns(self, df: pd.DataFrame, config: dict) -> pd.DataFrame:
        """
        Restrict to only the columns listed in config['final_columns'],
        and enforce their order. All other columns are dropped.
        """
        final_cols = config.get("final_columns")
        if not final_cols:
            return df

        # Check for missing columns
        missing = [c for c in final_cols if c not in df.columns]
        if missing:
            raise ValueError(f"Missing columns required for final output: {missing}")

        # Return only final_cols, in order
        return df[final_cols]
