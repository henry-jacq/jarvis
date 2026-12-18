import pymysql
from urllib.parse import urlparse

from jarvis.kernel.config import settings
from jarvis.kernel.db import engine, Base
import jarvis.engine.models  # Load models metadata

def ensure_mysql_database_exists():
    url = settings.DATABASE_URL
    if url.startswith("mysql"):
        parsed = urlparse(url)
        db_name = parsed.path.lstrip("/")
        user = parsed.username or "root"
        password = parsed.password or ""
        host = parsed.hostname or "localhost"
        port = parsed.port or 3306

        print(f"Ensuring MySQL database '{db_name}' exists on {host}:{port}...")
        try:
            conn = pymysql.connect(
                host=host,
                port=port,
                user=user,
                password=password
            )
            with conn.cursor() as cursor:
                cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` DEFAULT CHARACTER SET utf8mb4;")
            conn.commit()
            conn.close()
            print(f"Database '{db_name}' verified/created.")
        except Exception as e:
            print(f"Notice: Could not automatically create MySQL database '{db_name}': {e}")

def init_db():
    ensure_mysql_database_exists()
    print("Initializing database tables...")
    Base.metadata.create_all(bind=engine)
    print("Database initialization complete.")
