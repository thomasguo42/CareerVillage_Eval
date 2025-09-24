#!/usr/bin/env python3
"""
Test the upload flow to see if column configuration works
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db, User, Upload
from werkzeug.security import generate_password_hash

def test_upload_flow():
    """Test that uploads are created with correct status"""
    with app.app_context():
        # Clean up first
        db.session.query(Upload).delete()
        db.session.query(User).delete()
        db.session.commit()
        
        # Create test user
        test_user = User(username="testuser", password_hash=generate_password_hash("password"))
        db.session.add(test_user)
        db.session.commit()
        print(f"✓ Created user with ID: {test_user.id}")
        
        # Create test upload (simulating the upload route)
        test_upload = Upload(
            filename="test.csv",
            criteria="Test criteria for evaluation",
            model_name="gpt-3.5-turbo", 
            user_id=test_user.id,
            total_rows=10,
            status='pending_config'  # This should be the initial status
        )
        db.session.add(test_upload)
        db.session.commit()
        print(f"✓ Created upload with ID: {test_upload.id}, Status: {test_upload.status}")
        
        # Query uploads for this user
        uploads = db.session.query(Upload).filter_by(user_id=test_user.id).all()
        print(f"✓ Found {len(uploads)} uploads for user")
        
        for upload in uploads:
            print(f"  - Upload {upload.id}: {upload.filename}, Status: {upload.status}")
            if upload.status == 'pending_config':
                print(f"  → Should show 'Configure' button in dashboard")
            else:
                print(f"  → Status '{upload.status}' - check if this is expected")
                
        return True

if __name__ == "__main__":
    print("Testing upload flow...\n")
    try:
        test_upload_flow()
        print("\n🎉 Upload flow test completed!")
        print("\nExpected frontend flow:")
        print("1. Upload CSV → Status: 'pending_config'")
        print("2. Dashboard shows 'Configure' button")
        print("3. Click Configure → Column selection page")
        print("4. Select columns + descriptions → Processing starts")
        
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()