import os
import json
import pandas as pd
import re
import logging
import tempfile
import shutil
import errno
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging.handlers import RotatingFileHandler
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from openai import OpenAI

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-change-this'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///evalapp.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['PROCESSED_FOLDER'] = 'processed'
app.config['UPLOAD_TMP_DIR'] = os.path.abspath(os.path.join(os.path.dirname(__file__), 'tmp_uploads'))
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_CONTENT_LENGTH_MB', '64')) * 1024 * 1024  # bytes

# Ensure upload and log directories exist
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['PROCESSED_FOLDER'], exist_ok=True)
os.makedirs(app.config['UPLOAD_TMP_DIR'], exist_ok=True)
os.makedirs('logs', exist_ok=True)

# Redirect Python temp usage for multipart spooling to a controlled directory
os.environ['TMPDIR'] = app.config['UPLOAD_TMP_DIR']
tempfile.tempdir = app.config['UPLOAD_TMP_DIR']

# Configure rotating file logging to prevent disk fill
root_logger = logging.getLogger()
if not any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
    log_handler = RotatingFileHandler(
        filename=os.path.join('logs', 'app.log'),
        maxBytes=10 * 1024 * 1024,
        backupCount=5
    )
    log_formatter = logging.Formatter(
        '%(asctime)s [%(levelname)s] %(name)s: %(message)s'
    )
    log_handler.setFormatter(log_formatter)
    root_logger.addHandler(log_handler)
    # Set a reasonable default level
    if not root_logger.level or root_logger.level == logging.NOTSET:
        root_logger.setLevel(logging.INFO)

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# Models
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(120), nullable=False)
    uploads = db.relationship('Upload', backref='user', lazy=True)

class Upload(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    processed_filename = db.Column(db.String(255))
    upload_time = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(50), default='pending_config')  # pending_config -> processing -> completed
    criteria = db.Column(db.Text)
    model_name = db.Column(db.String(100))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    total_rows = db.Column(db.Integer)
    processed_rows = db.Column(db.Integer, default=0)
    default_threshold = db.Column(db.Float, default=0.5)
    results = db.relationship('EvalResult', backref='upload', lazy=True, cascade='all, delete-orphan')
    column_configs = db.relationship('ColumnConfig', backref='upload', lazy=True, cascade='all, delete-orphan')

class ColumnConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    upload_id = db.Column(db.Integer, db.ForeignKey('upload.id'), nullable=False)
    column_name = db.Column(db.String(255), nullable=False)
    column_description = db.Column(db.Text, nullable=False)
    order_index = db.Column(db.Integer, nullable=False)

class EvalResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    upload_id = db.Column(db.Integer, db.ForeignKey('upload.id'), nullable=False)
    row_index = db.Column(db.Integer, nullable=False)
    combined_content = db.Column(db.Text, nullable=False)
    contains_pii = db.Column(db.Boolean, nullable=False)
    quality_score = db.Column(db.Float, nullable=False)  # 0.0 to 1.0
    evaluation_reason = db.Column(db.Text)
    raw_data = db.Column(db.Text)  # JSON string of original row data

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

# PII Detection (from eval.py)
def detect_pii(text):
    if not isinstance(text, str):
        return False
    
    email_regex = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    phone_regex = r'(\d{3}[-\.\s]??\d{3}[-\.\s]??\d{4}|\(\d{3}\)\s*\d{3}[-\.\s]??\d{4}|\d{10})'
    
    if re.search(email_regex, text) or re.search(phone_regex, text):
        return True
    return False

def parse_threshold(value, default_value=0.5):
    """
    Parse a threshold value that may be a string with comma decimal separator.
    Returns a float clamped to [0.0, 1.0].
    """
    try:
        if isinstance(value, str):
            value = value.strip().replace(',', '.')
        threshold = float(value)
    except (TypeError, ValueError):
        threshold = default_value
    return max(0.0, min(1.0, threshold))

def evaluate_system_message_with_llm(combined_content, column_descriptions, criteria, client, model_name):
    if not isinstance(combined_content, str) or not combined_content.strip():
        return 0.0, "Empty or invalid content"
    
    try:
        # Build context about the columns
        context_info = "Content Information:\n"
        for col_name, description in column_descriptions.items():
            context_info += f"- {col_name}: {description}\n"
        
        prompt_instructions = f"""
        You are an AI assistant tasked with evaluating content quality based on specific criteria.
        
        {context_info}
        
        Evaluation Criteria: {criteria}
        
        Based on these criteria and the content context above, evaluate the following content.
        
        You must respond in this EXACT format:
        Score: [A decimal number between 0.0 and 1.0, where 0.0 = completely fails criteria, 1.0 = perfectly meets criteria]
        Reason: [Brief explanation of your scoring decision]
        
        Be precise with the score - use the full 0.0-1.0 range and provide nuanced scoring.
        """
        
        response = client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": prompt_instructions},
                {"role": "user", "content": combined_content}
            ],
            temperature=0.0,
            max_tokens=150
        )
        
        content = response.choices[0].message.content.strip()
        
        # Parse the response
        lines = content.split('\n')
        score_line = next((line for line in lines if line.startswith('Score:')), '')
        reason_line = next((line for line in lines if line.startswith('Reason:')), '')
        
        # Extract and validate score
        try:
            score_text = score_line.replace('Score:', '').strip()
            score = float(score_text)
            score = max(0.0, min(1.0, score))  # Clamp between 0.0 and 1.0
        except (ValueError, AttributeError):
            score = 0.0
            
        reason = reason_line.replace('Reason:', '').strip() if reason_line else "No reason provided"
        
        return score, reason
    
    except Exception as e:
        print(f"Error evaluating message: {e}")
        return 0.0, f"Error: {str(e)}"

def process_csv_file(upload_id, api_key):
    with app.app_context():
        upload = db.session.get(Upload, upload_id)
        if not upload:
            return
        
        try:
            client = OpenAI(api_key=api_key)
            
            # Get column configurations
            column_configs = db.session.query(ColumnConfig).filter_by(upload_id=upload_id)\
                .order_by(ColumnConfig.order_index).all()
            
            if not column_configs:
                upload.status = 'failed'
                db.session.commit()
                print("No column configurations found")
                return
            
            # Build column descriptions dict
            column_descriptions = {config.column_name: config.column_description 
                                 for config in column_configs}
            selected_columns = [config.column_name for config in column_configs]
            
            input_path = os.path.join(app.config['UPLOAD_FOLDER'], upload.filename)
            output_path = os.path.join(app.config['PROCESSED_FOLDER'], f"processed_{upload.filename}")
            
            chunk_size = 50  # Smaller chunks for more complex processing
            first_chunk = True
            total_processed = 0
            
            for chunk in pd.read_csv(input_path, chunksize=chunk_size):
                # Validate selected columns exist in the CSV
                missing_columns = [col for col in selected_columns if col not in chunk.columns]
                if missing_columns:
                    print(f"Missing columns in CSV: {missing_columns}")
                    upload.status = 'failed'
                    db.session.commit()
                    return
                
                # Combine selected columns into content for analysis
                combined_contents = []
                for idx, row in chunk.iterrows():
                    # Combine multiple columns with labels
                    content_parts = []
                    for col_name in selected_columns:
                        value = str(row[col_name]) if pd.notna(row[col_name]) else ""
                        if value.strip():
                            content_parts.append(f"{col_name}: {value}")
                    
                    combined_content = "\n".join(content_parts) if content_parts else "[Empty Content]"
                    combined_contents.append(combined_content)
                
                # Apply PII detection to combined content
                pii_results = [detect_pii(content) for content in combined_contents]
                
                # Process with LLM
                scores_map = {}
                reasons_map = {}
                
                with ThreadPoolExecutor(max_workers=3) as executor:  # Reduced workers for more complex requests
                    future_to_content = {
                        executor.submit(evaluate_system_message_with_llm, content, column_descriptions, 
                                      upload.criteria, client, upload.model_name): content 
                        for content in combined_contents if content.strip() and content != "[Empty Content]"
                    }
                    
                    for future in as_completed(future_to_content):
                        content = future_to_content[future]
                        try:
                            score, reason = future.result()
                            scores_map[content] = score
                            reasons_map[content] = reason
                        except Exception as exc:
                            print(f'Error processing content: {exc}')
                            scores_map[content] = 0.0
                            reasons_map[content] = f"Error: {str(exc)}"
                
                # Handle empty content that wasn't processed
                for content in combined_contents:
                    if content not in scores_map:
                        scores_map[content] = 0.0
                        reasons_map[content] = "Empty or invalid content - not evaluated"
                
                # Store results in database
                for i, (idx, row) in enumerate(chunk.iterrows()):
                    combined_content = combined_contents[i]
                    
                    eval_result = EvalResult(
                        upload_id=upload.id,
                        row_index=total_processed + i,
                        combined_content=combined_content,
                        contains_pii=pii_results[i],
                        quality_score=scores_map.get(combined_content, 0.0),
                        evaluation_reason=reasons_map.get(combined_content, 'No evaluation performed'),
                        raw_data=row.to_json()  # Store original row data as JSON
                    )
                    db.session.add(eval_result)
                
                # Create enhanced CSV for download
                chunk['combined_content'] = combined_contents
                chunk['contains_pii'] = pii_results
                chunk['quality_score'] = [scores_map.get(content, 0.0) for content in combined_contents]
                chunk['evaluation_reason'] = [reasons_map.get(content, 'No evaluation') for content in combined_contents]
                chunk['is_good_system_output'] = chunk['quality_score'].apply(lambda x: x >= upload.default_threshold)
                
                if first_chunk:
                    chunk.to_csv(output_path, mode='w', index=False, header=True)
                    first_chunk = False
                else:
                    chunk.to_csv(output_path, mode='a', index=False, header=False)
                
                total_processed += len(chunk)
                upload.processed_rows = total_processed
                db.session.commit()
                print(f"Processed chunk: {len(chunk)} rows, total: {total_processed}")
            
            upload.status = 'completed'
            upload.processed_filename = f"processed_{upload.filename}"
            db.session.commit()
            print(f"Processing completed for upload {upload_id}")
            
        except Exception as e:
            print(f"Error processing file: {e}")
            upload.status = 'failed'
            db.session.commit()

# Routes
@app.route('/')
def index():
    return redirect(url_for('dashboard') if current_user.is_authenticated else url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = db.session.query(User).filter_by(username=username).first()
        
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            return redirect(url_for('dashboard'))
        flash('Invalid username or password')
    
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        if db.session.query(User).filter_by(username=username).first():
            flash('Username already exists')
        else:
            user = User(username=username, password_hash=generate_password_hash(password))
            db.session.add(user)
            db.session.commit()
            flash('Registration successful')
            return redirect(url_for('login'))
    
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    uploads = db.session.query(Upload).filter_by(user_id=current_user.id).order_by(Upload.upload_time.desc()).all()
    return render_template('dashboard.html', uploads=uploads)

@app.route('/upload', methods=['GET', 'POST'])
@login_required
def upload_file():
    if request.method == 'POST':
        if 'file' not in request.files:
            flash('No file part in the request')
            return redirect(request.url)
        file = request.files['file']
        api_key = request.form['api_key']
        model_name = request.form['model_name']
        criteria = request.form['criteria']
        
        if file and file.filename.endswith('.csv'):
            filename = secure_filename(file.filename)
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            try:
                file.save(file_path)
            except OSError as e:
                if getattr(e, 'errno', None) == errno.ENOSPC:
                    # Attempt to remove a partially written file
                    try:
                        if os.path.exists(file_path):
                            os.remove(file_path)
                    except Exception:
                        pass
                    return ('Insufficient storage on server. Please try again later.', 507)
                raise
            
            # Get file row count
            try:
                df = pd.read_csv(file_path)
                total_rows = len(df)
            except:
                total_rows = 0
            
            upload = Upload(
                filename=filename,
                criteria=criteria,
                model_name=model_name,
                user_id=current_user.id,
                total_rows=total_rows,
                status='pending_config'
            )
            db.session.add(upload)
            db.session.commit()
            
            # Store API key in session temporarily
            session['temp_api_key'] = api_key
            
            flash('File uploaded successfully! Please configure columns for analysis.')
            return redirect(url_for('configure_columns', upload_id=upload.id))
        
        flash('Please upload a valid CSV file')
    
    return render_template('upload.html')

# Preflight disk space for uploads to avoid ENOSPC during multipart parsing
@app.before_request
def preflight_upload_space_check():
    try:
        if request.endpoint == 'upload_file' and request.method == 'POST':
            content_length = request.content_length or 0
            # Reserve 50MB buffer for system
            reserved_bytes = 50 * 1024 * 1024
            free_bytes = shutil.disk_usage(app.config['UPLOAD_TMP_DIR']).free
            if content_length and (content_length + reserved_bytes > free_bytes):
                return ('Insufficient storage on server for this upload. Please try a smaller file or retry later.', 507)
    except Exception:
        # Never block requests on preflight errors
        pass

# Friendly errors for common upload failures
@app.errorhandler(413)
def handle_request_entity_too_large(e):
    return ('File is too large. Please upload a smaller CSV.', 413)

# Note: 507 (Insufficient Storage) is not a built-in Flask/Werkzeug code,
# so we return 507 responses inline where needed instead of registering a handler.

@app.route('/configure_columns/<int:upload_id>', methods=['GET', 'POST'])
@login_required
def configure_columns(upload_id):
    upload = db.session.query(Upload).filter_by(id=upload_id, user_id=current_user.id).first()
    if not upload or upload.status != 'pending_config':
        flash('Upload not found or not in configuration state')
        return redirect(url_for('dashboard'))
    
    # Read CSV to get column names and sample data
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], upload.filename)
    try:
        df = pd.read_csv(file_path)
        columns = df.columns.tolist()
        sample_data = df.head(3).to_dict('records')  # First 3 rows as examples
    except Exception as e:
        flash(f'Error reading CSV file: {str(e)}')
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        selected_columns = request.form.getlist('selected_columns')
        threshold = parse_threshold(request.form.get('threshold'), default_value=upload.default_threshold or 0.5)
        
        if not selected_columns:
            flash('Please select at least one column for analysis')
            return render_template('configure_columns.html', upload=upload, columns=columns, sample_data=sample_data)
        
        # Clear existing column configs
        db.session.query(ColumnConfig).filter_by(upload_id=upload.id).delete()
        
        # Save column configurations
        for i, col_name in enumerate(selected_columns):
            description = request.form.get(f'description_{col_name}', '')
            if not description.strip():
                flash(f'Please provide a description for column: {col_name}')
                return render_template('configure_columns.html', upload=upload, columns=columns, sample_data=sample_data)
            
            config = ColumnConfig(
                upload_id=upload.id,
                column_name=col_name,
                column_description=description,
                order_index=i
            )
            db.session.add(config)
        
        # Update upload with threshold and start processing
        upload.default_threshold = threshold
        upload.status = 'processing'
        db.session.commit()
        
        # Start processing in background
        api_key = session.get('temp_api_key')
        if api_key:
            import threading
            thread = threading.Thread(target=process_csv_file, args=(upload.id, api_key))
            thread.start()
            session.pop('temp_api_key', None)  # Clean up
            
        flash('Configuration saved! Processing started.')
        return redirect(url_for('dashboard'))
    
    return render_template('configure_columns.html', upload=upload, columns=columns, sample_data=sample_data)

@app.route('/download/<int:upload_id>')
@login_required
def download_file(upload_id):
    upload = db.session.query(Upload).filter_by(id=upload_id, user_id=current_user.id).first()
    if upload and upload.status == 'completed':
        file_path = os.path.join(app.config['PROCESSED_FOLDER'], upload.processed_filename)
        return send_file(file_path, as_attachment=True)
    flash('File not ready for download')
    return redirect(url_for('dashboard'))

@app.route('/results/<int:upload_id>')
@login_required
def view_results(upload_id):
    upload = db.session.query(Upload).filter_by(id=upload_id, user_id=current_user.id).first()
    if not upload:
        flash('Upload not found')
        return redirect(url_for('dashboard'))
    
    if upload.status != 'completed':
        flash('Processing not yet completed')
        return redirect(url_for('dashboard'))
    
    # Get threshold from request or use default (robust parsing incl. comma decimals)
    raw_threshold = request.args.get('threshold', None)
    current_threshold = parse_threshold(raw_threshold if raw_threshold is not None else upload.default_threshold,
                                       default_value=upload.default_threshold or 0.5)

    # Determine active filter
    active_filter = (request.args.get('score_filter') or request.args.get('filter') or 'all').lower()
    if active_filter not in {'all', 'good', 'bad', 'pii', 'no_pii'}:
        active_filter = 'all'

    # Additional filters
    score_min_param = request.args.get('score_min')
    score_max_param = request.args.get('score_max')
    score_min = parse_threshold(score_min_param, default_value=0.0) if score_min_param is not None else None
    score_max = parse_threshold(score_max_param, default_value=1.0) if score_max_param is not None else None
    pii_param = request.args.get('pii')  # 'true' | 'false' | None
    search_text = request.args.get('q', type=str, default='')
    
    # Get results with pagination
    page = request.args.get('page', 1, type=int)
    per_page = 50  # Show 50 results per page
    
    results_query = db.session.query(EvalResult).filter_by(upload_id=upload_id)

    # Apply server-side filtering before pagination
    if active_filter == 'good':
        results_query = results_query.filter(EvalResult.quality_score >= current_threshold)
    elif active_filter == 'bad':
        results_query = results_query.filter(EvalResult.quality_score < current_threshold)
    elif active_filter == 'pii':
        results_query = results_query.filter(EvalResult.contains_pii == True)
    elif active_filter == 'no_pii':
        results_query = results_query.filter(EvalResult.contains_pii == False)

    # Score range filter
    if score_min is not None:
        results_query = results_query.filter(EvalResult.quality_score >= score_min)
    if score_max is not None:
        results_query = results_query.filter(EvalResult.quality_score <= score_max)

    # PII boolean filter
    if pii_param is not None:
        if isinstance(pii_param, str):
            pii_param_lower = pii_param.lower()
            if pii_param_lower in ('true', '1', 'yes', 'y'):
                results_query = results_query.filter(EvalResult.contains_pii == True)
            elif pii_param_lower in ('false', '0', 'no', 'n'):
                results_query = results_query.filter(EvalResult.contains_pii == False)

    # Text search (combined content only to keep it simple)
    if search_text:
        like_pattern = f"%{search_text}%"
        results_query = results_query.filter(EvalResult.combined_content.ilike(like_pattern))

    results = results_query.order_by(EvalResult.row_index).paginate(page=page, per_page=per_page, error_out=False)
    
    # Get column configurations for display
    column_configs = db.session.query(ColumnConfig).filter_by(upload_id=upload_id)\
        .order_by(ColumnConfig.order_index).all()
    
    # Calculate dynamic statistics based on current threshold
    all_results = db.session.query(EvalResult).filter_by(upload_id=upload_id).all()
    total_results = len(all_results)
    good_results = sum(1 for r in all_results if r.quality_score >= current_threshold)
    pii_results = sum(1 for r in all_results if r.contains_pii)
    
    # Calculate score distribution for histogram
    score_ranges = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    score_distribution = []
    for i in range(len(score_ranges) - 1):
        count = sum(1 for r in all_results 
                   if score_ranges[i] <= r.quality_score < score_ranges[i + 1])
        score_distribution.append(count)
    # Handle 1.0 scores
    score_distribution[-1] += sum(1 for r in all_results if r.quality_score == 1.0)
    
    stats = {
        'total': total_results,
        'good': good_results,
        'bad': total_results - good_results,
        'pii': pii_results,
        'good_percentage': round((good_results / total_results * 100) if total_results > 0 else 0, 1),
        'pii_percentage': round((pii_results / total_results * 100) if total_results > 0 else 0, 1),
        'avg_score': round(sum(r.quality_score for r in all_results) / total_results if total_results > 0 else 0, 3),
        'current_threshold': current_threshold,
        'score_distribution': score_distribution
    }
    
    return render_template(
        'results.html',
        upload=upload,
        results=results,
        stats=stats,
        column_configs=column_configs,
        current_threshold=current_threshold,
        active_filter=active_filter,
        score_min=score_min_param,
        score_max=score_max_param,
        pii_filter=pii_param,
        search_text=search_text,
    )

@app.route('/update_threshold/<int:upload_id>', methods=['POST'])
@login_required
def update_threshold(upload_id):
    """AJAX endpoint to update default threshold for an upload"""
    upload = db.session.query(Upload).filter_by(id=upload_id, user_id=current_user.id).first()
    if not upload:
        return jsonify({'error': 'Upload not found'}), 404
    
    try:
        new_threshold = parse_threshold((request.json or {}).get('threshold'), default_value=upload.default_threshold or 0.5)
        
        upload.default_threshold = new_threshold
        db.session.commit()
        
        return jsonify({'success': True, 'threshold': new_threshold})
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid threshold value'}), 400

@app.route('/status/<int:upload_id>')
@login_required
def get_status(upload_id):
    upload = db.session.query(Upload).filter_by(id=upload_id, user_id=current_user.id).first()
    if upload:
        return jsonify({
            'status': upload.status,
            'processed_rows': upload.processed_rows,
            'total_rows': upload.total_rows
        })
    return jsonify({'error': 'Upload not found'}), 404

@app.route('/debug_uploads')
@login_required
def debug_uploads():
    """Debug route to see upload statuses"""
    uploads = db.session.query(Upload).filter_by(user_id=current_user.id).all()
    debug_info = []
    for upload in uploads:
        debug_info.append({
            'id': upload.id,
            'filename': upload.filename,
            'status': upload.status,
            'upload_time': upload.upload_time.strftime('%Y-%m-%d %H:%M:%S')
        })
    return f"<h2>Debug: Your Uploads</h2><pre>{debug_info}</pre><br><a href='/dashboard'>Back to Dashboard</a>"

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    debug_mode = os.environ.get('FLASK_DEBUG', '0') == '1'
    use_reloader = os.environ.get('FLASK_USE_RELOADER', '0') == '1'
    app.run(debug=debug_mode, host='0.0.0.0', port=5000, use_reloader=use_reloader)