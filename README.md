# CSV Evaluation Web App

A simple web application that processes CSV files to detect PII and evaluate system outputs using OpenAI models, based on the functionality in `eval.py`.

## Features

- **User Authentication**: Simple login/register system
- **File Upload**: Upload CSV files with a 'description' column
- **OpenAI Integration**: Choose models (GPT-3.5, GPT-4) and provide API keys
- **Custom Criteria**: Define your own evaluation criteria for what makes a "good" system output
- **PII Detection**: Automatically detect emails and phone numbers in text
- **Results Download**: Download processed CSV with boolean flags
- **Upload History**: View past uploads and their processing status

## Requirements

- Python 3.8+
- OpenAI API key

## Quick Start

### Option 1: Using the run script
```bash
chmod +x run.py
# Run in foreground (original behavior)
python3 run.py

# Or run as a background service (persists after closing the terminal/IDE)
python3 run.py start

# Check status / view PID and log path
python3 run.py status

# Stop the background service
python3 run.py stop

# Restart the background service
python3 run.py restart

# Logs are written to ./logs/app.log
```

### Option 2: Manual setup
```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Run the app
python app.py
```

The web app will be available at http://localhost:5000

### Notes for background mode
- The script manages a PID file at `app.pid` and writes logs to `logs/app.log`.
- To avoid multiple worker PIDs, the app disables Flask's auto-reloader by default in background mode. You can override by setting `FLASK_USE_RELOADER=1` before starting.
- To enable debug in foreground or background, set `FLASK_DEBUG=1`.

## Usage

1. **Register/Login**: Create an account or log in
2. **Upload CSV**: 
   - Upload a CSV file with a 'description' column
   - Provide your OpenAI API key
   - Choose an OpenAI model
   - Enter evaluation criteria (e.g., "A good message is helpful and coherent")
3. **Processing**: The app will process your file in chunks
4. **Download**: Once complete, download the processed CSV with additional columns:
   - `contains_pii`: Boolean flag for PII detection
   - `is_good_system_output`: Boolean flag based on your criteria

## CSV Format

Your input CSV must contain a 'description' column with the text to evaluate:

```csv
id,description,other_columns...
1,"This is a helpful response that answers the user's question.",value1
2,"This response contains my email: user@example.com",value2
3,"Random nonsensical text that doesn't help anyone.",value3
```

## Output

The processed CSV will include your original data plus:

```csv
id,description,other_columns...,contains_pii,is_good_system_output
1,"This is a helpful response that answers the user's question.",value1,False,True
2,"This response contains my email: user@example.com",value2,True,False
3,"Random nonsensical text that doesn't help anyone.",value3,False,False
```

## Security Notes

- API keys are stored temporarily in session during processing
- For production use, implement proper encryption for API key storage
- The app uses SQLite for simplicity - consider PostgreSQL for production

## Based on eval.py

This web app replicates the functionality of the original `eval.py` script with a user-friendly interface.