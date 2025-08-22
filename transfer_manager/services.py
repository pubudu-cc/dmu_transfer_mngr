import json
import pandas as pd
import sqlite3
import os
from datetime import datetime
from django.conf import settings
from .models import TransferJob


class DataTransferService:
    def __init__(self, job_id):
        self.job = TransferJob.objects.get(id=job_id)
        self.db_path = os.path.join(settings.BASE_DIR, "db.sqlite3")

    def run_extraction(self):
        try:
            self.job.status = "processing"
            self.job.save()

            # Load config
            config = self.load_config()

            # Extract data
            df = self.extract_data(config)

            # Apply mappings
            df = self.apply_mappings(df, config.get("mappings", {}))

            # Add derived columns
            df = self.add_derived_columns(df, config.get("derived_columns", {}))

            # Save output
            output_path = self.save_output(df)

            self.job.status = "completed"
            self.job.output_file = output_path
            self.job.completed_at = datetime.now()
            self.job.save()

            return True

        except Exception as e:
            self.job.status = "failed"
            self.job.error_message = str(e)
            self.job.save()
            return False

    def load_config(self):
        with open(self.job.config_file.path, "r") as f:
            return json.load(f)

    def extract_data(self, config):
        conn = sqlite3.connect(self.db_path)

        tables = config.get("tables", [])
        joins = config.get("joins", [])

        if len(tables) == 1 and not joins:
            # Simple single table query
            query = f"SELECT * FROM {tables[0]}"
        else:
            # Build complex query with joins
            query = self.build_join_query(tables, joins)

        df = pd.read_sql_query(query, conn)
        conn.close()

        return df

    def build_join_query(self, tables, joins):
        if not tables:
            raise ValueError("No tables specified")

        # Start with the first table
        query = f"SELECT * FROM {tables[0]}"

        # Add joins
        for join in joins:
            left_parts = join["left"].split(".")
            right_parts = join["right"].split(".")

            right_table = right_parts[0]
            if right_table not in tables:
                continue

            join_type = join.get("type", "INNER")
            query += (
                f" {join_type} JOIN {right_table} ON {join['left']} = {join['right']}"
            )

        return query

    def apply_mappings(self, df, mappings):
        if not mappings:
            return df

        # Create rename dictionary
        rename_dict = {}
        for db_col, output_col in mappings.items():
            if db_col in df.columns:
                rename_dict[db_col] = output_col

        return df.rename(columns=rename_dict)

    def add_derived_columns(self, df, derived_columns):
        if not derived_columns:
            return df

        for col_name, expression in derived_columns.items():
            try:
                # Simple string concatenation support
                if "+" in expression and "'" in expression:
                    # Parse simple concatenation like: "metadata.assay + '_' + metadata.measurement"
                    df[col_name] = eval(
                        expression, {"__builtins__": {}}, df.to_dict("series")
                    )
                else:
                    # For other expressions, you can extend this
                    df[col_name] = expression
            except Exception as e:
                df[col_name] = f"Error: {str(e)}"

        return df

    def save_output(self, df):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"transfer_{self.job.id}_{timestamp}.csv"
        output_path = os.path.join(settings.MEDIA_ROOT, "output", filename)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        df.to_csv(output_path, index=False)

        return f"output/{filename}"
