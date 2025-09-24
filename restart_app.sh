#!/bin/bash
echo "Stopping any existing Flask processes..."
pkill -f "python.*app.py" || echo "No existing Flask processes found"
pkill -f "python.*run.py" || echo "No existing run.py processes found"

# Wait a moment for processes to terminate
sleep 2

echo "Starting fresh Flask app..."
source venv/bin/activate
python app.py