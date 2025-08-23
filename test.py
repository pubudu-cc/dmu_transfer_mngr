import sqlite3

conn = sqlite3.connect("db.sqlite3")
cursor = conn.cursor()

cursor.execute("PRAGMA table_info(assay_results);")
for row in cursor.fetchall():
    print(row)
