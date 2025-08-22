#!/usr/bin/env python3
"""
DMU Transfer Manager - Project Structure Setup Script
This script creates the complete folder structure for the DMU Transfer Manager project.
"""

import os
import sys
from pathlib import Path


def create_directory_structure():
    """Create the complete directory structure for DMU Transfer Manager"""

    # Define the project structure
    directories = [
        # Main directories
        ".vscode",
        "dmu_transfer_mngr",
        "transfer_manager",
        "transfer_manager/migrations",
        "transfer_manager/services",
        "templates",
        "static",
        "static/js",
        "static/css",
        "static/images",
        "media",
        "media/uploads",
        "media/uploads/configs",
        "media/output",
        # Documentation and scripts
        "docs",
        "scripts",
        # Testing
        "tests",
        # Logs (for production)
        "logs",
    ]

    # Create directories
    print("🚀 Creating DMU Transfer Manager project structure...")
    print("-" * 60)

    for directory in directories:
        dir_path = Path(directory)
        if not dir_path.exists():
            dir_path.mkdir(parents=True, exist_ok=True)
            print(f"✅ Created: {directory}/")
        else:
            print(f"⚠️  Already exists: {directory}/")

    # Create important files with basic content
    files_to_create = {
        ".gitignore": """# DMU Transfer Manager - Git Ignore File
# Python
__pycache__/
*.py[cod]
*$py.class
*.so
.Python
build/
develop-eggs/
dist/
downloads/
eggs/
.eggs/
lib/
lib64/
parts/
sdist/
var/
wheels/
*.egg-info/
.installed.cfg
*.egg

# Virtual Environments
env/
venv/
ENV/
env.bak/
venv.bak/
.conda/

# Django
*.log
local_settings.py
db.sqlite3
db.sqlite3-journal
staticfiles/
collected_static/

# Media Files (uploaded content)
media/uploads/*
!media/uploads/.gitkeep
media/output/*
!media/output/.gitkeep

# Environment Variables & Secrets
.env
.env.local
.env.development
.env.production
secrets.json

# IDE
.vscode/
.idea/
*.swp
*.swo
*~

# OS
.DS_Store
.DS_Store?
._*
.Spotlight-V100
.Trashes
ehthumbs.db
Thumbs.db

# Testing
.coverage
.pytest_cache/
coverage.xml
*.cover

# Logs
logs/*.log
*.log.*

# Temporary files
*.tmp
*.backup
""",
        ".vscode/settings.json": """{
    "python.defaultInterpreterPath": "./venv/bin/python",
    "python.terminal.activateEnvironment": true,
    "files.associations": {
        "*.html": "html"
    },
    "emmet.includeLanguages": {
        "html": "html"
    },
    "python.linting.enabled": true,
    "python.linting.pylintEnabled": true,
    "editor.formatOnSave": true,
    "python.formatting.provider": "black"
}""",
        "README.md": """# DMU Transfer Manager

A Django-based web application for managing data transfers with configurable extraction rules.

## Features
- JSON configuration-based data extraction
- Multi-table joins and column mapping
- Derived column creation
- CSV export functionality
- Real-time job status tracking
- Vue.js + Tailwind CSS frontend

## Quick Start
1. Follow the setup guide in the documentation
2. Activate your mamba environment: `mamba activate dmu-transfer-mngr`
3. Run migrations: `python manage.py migrate`
4. Start the server: `python manage.py runserver`

## Technology Stack
- Backend: Django + Django REST Framework
- Frontend: Vue.js 3 + Tailwind CSS
- Database: SQLite (development) / PostgreSQL (production)
- Data Processing: Pandas
""",
        "media/uploads/.gitkeep": "# Keep this directory in git",
        "media/output/.gitkeep": "# Keep this directory in git",
        "docs/README.md": "# DMU Transfer Manager Documentation",
        "scripts/README.md": "# Utility Scripts",
        "tests/README.md": "# Test Files",
        "logs/.gitkeep": "# Keep this directory for logs",
    }

    print("\n📄 Creating essential files...")
    print("-" * 60)

    for file_path, content in files_to_create.items():
        file_obj = Path(file_path)
        if not file_obj.exists():
            # Create parent directories if they don't exist
            file_obj.parent.mkdir(parents=True, exist_ok=True)
            with open(file_obj, "w") as f:
                f.write(content)
            print(f"✅ Created: {file_path}")
        else:
            print(f"⚠️  Already exists: {file_path}")

    print("\n🎉 Project structure created successfully!")
    print("\n📁 Next steps:")
    print("1. Run: django-admin startproject dmu_transfer_mngr .")
    print("2. Run: python manage.py startapp transfer_manager")
    print("3. Continue with the setup guide")
    print("\n" + "=" * 60)


if __name__ == "__main__":
    # Check if we're in the right directory
    if Path("dmu_transfer_mngr").exists() and Path("manage.py").exists():
        print("⚠️  Django project already exists in this directory!")
        print("This script should be run in an empty directory.")
        response = input("Continue anyway? (y/N): ")
        if response.lower() not in ["y", "yes"]:
            sys.exit(0)

    create_directory_structure()
