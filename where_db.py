from app import db
print("Database URI:", db.engine.url)
print("Tables:", db.engine.table_names())
