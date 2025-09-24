#!/usr/bin/env python3
"""
Clear all uploads to test fresh column configuration flow
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db, Upload, EvalResult, ColumnConfig

def clear_all_uploads():
    """Clear all uploads and related data"""
    with app.app_context():
        # Delete in proper order due to foreign keys
        deleted_results = db.session.query(EvalResult).count()
        deleted_configs = db.session.query(ColumnConfig).count()
        deleted_uploads = db.session.query(Upload).count()
        
        db.session.query(EvalResult).delete()
        db.session.query(ColumnConfig).delete()
        db.session.query(Upload).delete()
        db.session.commit()
        
        print(f"✓ Cleared {deleted_results} eval results")
        print(f"✓ Cleared {deleted_configs} column configs")
        print(f"✓ Cleared {deleted_uploads} uploads")
        print("\nNow when you upload a new CSV, it should show the column configuration page!")

if __name__ == "__main__":
    print("Clearing all uploads to test fresh flow...\n")
    clear_all_uploads()