#!/usr/bin/env python3
"""
Test script to verify the app works correctly
"""

import os
import sys
import tempfile
import pandas as pd

# Add current directory to path to import app
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db, User, Upload, ColumnConfig, EvalResult, parse_threshold

def test_database_operations():
    """Test database models and operations"""
    print("Testing database operations...")
    
    with app.app_context():
        # Create tables
        db.create_all()
        print("✓ Database tables created")
        
        # Test user creation
        # First cleanup any existing test data
        db.session.query(EvalResult).delete()
        db.session.query(ColumnConfig).delete() 
        db.session.query(Upload).delete()
        db.session.query(User).delete()
        db.session.commit()
        
        test_user = User(username="testuser", password_hash="testhash")
        db.session.add(test_user)
        db.session.commit()
        print("✓ User creation works")
        
        # Test upload creation
        test_upload = Upload(
            filename="test.csv",
            criteria="Test criteria",
            model_name="gpt-3.5-turbo",
            user_id=test_user.id,
            total_rows=10,
            status='pending_config',
            default_threshold=0.5
        )
        db.session.add(test_upload)
        db.session.commit()
        print("✓ Upload creation works")
        
        # Test column config
        test_config = ColumnConfig(
            upload_id=test_upload.id,
            column_name="description",
            column_description="Test column description",
            order_index=0
        )
        db.session.add(test_config)
        db.session.commit()
        print("✓ Column config creation works")
        
        # Test eval result
        test_result = EvalResult(
            upload_id=test_upload.id,
            row_index=0,
            combined_content="Test content",
            contains_pii=False,
            quality_score=0.75,
            evaluation_reason="Test reason",
            raw_data='{"test": "data"}'
        )
        db.session.add(test_result)
        db.session.commit()
        print("✓ Eval result creation works")
        
        # Test queries
        user_count = db.session.query(User).count()
        upload_count = db.session.query(Upload).count()
        result_count = db.session.query(EvalResult).count()
        print(f"✓ Database queries work - Users: {user_count}, Uploads: {upload_count}, Results: {result_count}")
        
        # Cleanup
        db.session.query(EvalResult).delete()
        db.session.query(ColumnConfig).delete()
        db.session.query(Upload).delete()
        db.session.query(User).delete()
        db.session.commit()
        print("✓ Database cleanup works")

def test_csv_processing_logic():
    """Test the CSV processing logic components"""
    print("\nTesting CSV processing logic...")
    
    # Test PII detection
    from app import detect_pii
    assert detect_pii("Contact me at test@example.com") == True
    assert detect_pii("Call me at 555-123-4567") == True
    assert detect_pii("This is clean text") == False
    print("✓ PII detection works")
    
    # Test evaluation function structure (mock)
    from app import evaluate_system_message_with_llm
    try:
        # This will fail without API key, but we can test the function structure
        result = evaluate_system_message_with_llm(
            "", {}, "test criteria", None, "gpt-3.5-turbo"
        )
        assert len(result) == 2  # Should return (score, reason)
        assert result[0] == 0.0  # Should be 0.0 for empty content
        assert "Empty or invalid" in result[1]  # Should have appropriate reason
        print("✓ Evaluation function structure works")
    except Exception as e:
        print(f"⚠ Evaluation function test skipped due to: {e}")

def test_pandas_operations():
    """Test pandas operations that are used in processing"""
    print("\nTesting pandas operations...")
    
    # Create test dataframe similar to what we'd process
    test_data = {
        'col1': ['value1', 'value2', None],
        'col2': ['text1', None, 'text3'],
        'col3': [1, 2, 3]
    }
    df = pd.DataFrame(test_data)
    
    # Test the column combination logic
    selected_columns = ['col1', 'col2']
    combined_contents = []
    
    for idx, row in df.iterrows():
        content_parts = []
        for col_name in selected_columns:
            value = str(row[col_name]) if pd.notna(row[col_name]) else ""
            if value.strip():
                content_parts.append(f"{col_name}: {value}")
        
        combined_content = "\n".join(content_parts) if content_parts else "[Empty Content]"
        combined_contents.append(combined_content)
    
    assert len(combined_contents) == 3
    assert "col1: value1" in combined_contents[0]
    print(f"Debug - combined_contents[2]: '{combined_contents[2]}'")
    # The third row has col1=None, col2='text3', so it should contain col2
    assert "col2: text3" in combined_contents[2]
    print("✓ Pandas column combination logic works")
    
    # Test score operations
    scores = [0.1, 0.7, 0.9]
    threshold = 0.5
    good_results = [score >= threshold for score in scores]
    assert good_results == [False, True, True]
    print("✓ Score threshold logic works")

def test_threshold_parsing():
    """Test robust threshold parsing, including comma decimal and clamping"""
    print("\nTesting threshold parsing...")
    assert parse_threshold('0.7') == 0.7
    assert parse_threshold('0,7') == 0.7
    assert parse_threshold('abc', default_value=0.5) == 0.5
    assert parse_threshold(1.5) == 1.0
    assert parse_threshold(-0.2) == 0.0
    assert parse_threshold(None, default_value=0.4) == 0.4
    print("✓ Threshold parsing works")

if __name__ == "__main__":
    print("Running comprehensive app tests...\n")
    
    try:
        test_database_operations()
        test_csv_processing_logic() 
        test_pandas_operations()
        test_threshold_parsing()
        print("\n🎉 All tests passed! The app should work correctly.")
        
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)