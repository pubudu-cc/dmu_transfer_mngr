import os
import django
import sqlite3

# Set up Django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "dmu_transfer_mngr.settings")
django.setup()

# Create sample tables in the database
conn = sqlite3.connect("db.sqlite3")
cursor = conn.cursor()

# Create sample tables
cursor.execute("""
CREATE TABLE IF NOT EXISTS assay_results (
    id INTEGER PRIMARY KEY,
    sample_id INTEGER,
    result REAL,
    measurement_type TEXT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS metadata (
    id INTEGER PRIMARY KEY,
    sample_id INTEGER,
    assay TEXT,
    measurement TEXT,
    date_created TEXT
)
""")

# Insert sample data
cursor.execute(
    "INSERT INTO assay_results (sample_id, result, measurement_type) VALUES (1, 95.5, 'concentration')"
)
cursor.execute(
    "INSERT INTO assay_results (sample_id, result, measurement_type) VALUES (2, 87.2, 'concentration')"
)

cursor.execute(
    "INSERT INTO metadata (sample_id, assay, measurement, date_created) VALUES (1, 'PCR', 'DNA', '2024-01-01')"
)
cursor.execute(
    "INSERT INTO metadata (sample_id, assay, measurement, date_created) VALUES (2, 'ELISA', 'Protein', '2024-01-02')"
)

conn.commit()
conn.close()

print("Sample data created successfully!")
