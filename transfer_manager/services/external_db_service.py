import sqlite3
import configparser
import os
import pandas as pd

# Load DB config
config = configparser.ConfigParser()
config.read(os.path.join(os.path.dirname(__file__), "../../db_config.ini"))

DB_ENGINE = config.get("database", "ENGINE", fallback="sqlite3")
DB_NAME = config.get("database", "NAME", fallback="external_data.db")


def get_external_connection():
    if DB_ENGINE == "sqlite3":
        return sqlite3.connect(DB_NAME)
    else:
        raise NotImplementedError(f"DB engine {DB_ENGINE} not implemented yet.")


def fetch_table_data(table_name, filters=None):
    """
    Retrieve data from the external DB with optional filters.
    filters: dict, e.g., {'type': 'PCR', 'run': '2025-01'}
    """
    conn = get_external_connection()
    try:
        query = f"SELECT * FROM {table_name}"
        if filters:
            conditions = []
            for k, v in filters.items():
                conditions.append(f"{k} = ?")
            query += " WHERE " + " AND ".join(conditions)
            params = list(filters.values())
            df = pd.read_sql_query(query, conn, params=params)
        else:
            df = pd.read_sql_query(query, conn)
        return df
    finally:
        conn.close()
