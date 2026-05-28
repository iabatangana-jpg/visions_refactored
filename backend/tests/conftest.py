"""
pytest configuration for Visions Talents backend tests.
Sets required environment variables before any tests run.
"""
import os
import sys

# Set test environment variables before importing any app modules
os.environ.setdefault("SECRET_KEY",    "test-secret-key-minimum-32-characters-long!!")
os.environ.setdefault("ENVIRONMENT",   "test")
os.environ.setdefault("DATABASE_URL",  "sqlite:///./test.db")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:3000")

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
