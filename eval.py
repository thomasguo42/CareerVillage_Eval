import pandas as pd
import re
from openai import OpenAI # Import the new OpenAI class
from concurrent.futures import ThreadPoolExecutor, as_completed
import os # Recommended for handling API keys

# --- Configuration ---
# It's best practice to set the API key as an environment variable
# client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
# For quick testing in a notebook, you can still do this:
client = OpenAI(api_key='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')


# --- PII Detection ---
def detect_pii(text):
    """
    Detects potential PII in a given text using regular expressions.
    Returns True if PII is found, False otherwise.
    """
    if not isinstance(text, str):
        return False

    # Regex for emails, phone numbers
    email_regex = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    phone_regex = r'(\d{3}[-\.\s]??\d{3}[-\.\s]??\d{4}|\(\d{3}\)\s*\d{3}[-\.\s]??\d{4}|\d{10})'
    
    if re.search(email_regex, text) or re.search(phone_regex, text):
        return True
    return False

# --- LLM-based System Message Evaluation (UPDATED FUNCTION) ---
def evaluate_system_message_with_llm(system_message):
    """
    Uses an LLM to evaluate if a system message is 'good'.
    Returns True for good, False for bad.
    This function is updated for openai>=1.0.0.
    """
    if not isinstance(system_message, str) or not system_message.strip():
        return False  # Not a good response if empty

    try:
        # This is the prompt engineering part. You can adjust this for your specific needs.
        prompt_instructions = """
        You are an AI assistant tasked with evaluating system-generated messages.
        A 'good' message is helpful, relevant, coherent, and grammatically correct.
        A 'bad' message is nonsensical, irrelevant, or unhelpful.
        
        Based on these criteria, evaluate the following system message.
        Respond with only 'Good' or 'Bad'.
        """
        
        # *** NEW API CALL SYNTAX ***
        response = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": prompt_instructions},
                {"role": "user", "content": system_message}
            ],
            temperature=0.0,
            max_tokens=5
        )
        
        # *** NEW RESPONSE ACCESS SYNTAX ***
        evaluation = response.choices[0].message.content.strip().lower()
        return evaluation == 'good'

    except Exception as e:
        # Print the error with more context
        print(f"Error evaluating message: '{system_message[:50]}...'. Error: {e}")
        return False

# --- Main Processing Function ---
def analyze_chat_data(input_csv_path, output_csv_path):
    """
    Reads a large CSV in chunks, processes each chunk for PII and system message quality,
    and saves the result to a new CSV.
    """
    chunk_size = 1000  # Adjust based on your system's memory
    first_chunk = True

    for chunk in pd.read_csv(input_csv_path, chunksize=chunk_size):
        # Apply PII detection to the 'description' column
        chunk['contains_pii'] = chunk['description'].apply(detect_pii)
        
        # --- Evaluate system messages in parallel for speed ---
        system_messages = chunk['description'].dropna().tolist()
        
        # Create a dictionary to hold results for messages
        results_map = {}
        
        with ThreadPoolExecutor(max_workers=10) as executor: # Adjust max_workers based on your API rate limits
            future_to_message = {executor.submit(evaluate_system_message_with_llm, msg): msg for msg in system_messages}
            
            for future in as_completed(future_to_message):
                message = future_to_message[future]
                try:
                    # Store the result with the message as the key
                    results_map[message] = future.result()
                except Exception as exc:
                    print(f'"{message[:50]}..." generated an exception: {exc}')
                    results_map[message] = False # Default to False on error

        # Map the results back to the chunk's new column
        chunk['is_good_system_output'] = chunk['description'].map(results_map)
        
        # --- Save the processed chunk ---
        if first_chunk:
            chunk.to_csv(output_csv_path, mode='w', index=False, header=True)
            first_chunk = False
        else:
            chunk.to_csv(output_csv_path, mode='a', index=False, header=False)
            
        print(f"Processed and saved a chunk of {len(chunk)} rows.")

# --- Running the script ---
if __name__ == '__main__':
    # Replace with your file paths
    input_file = 'coach_convo_examples.csv'
    output_file = 'analyzed_chat_data.csv'
    
    # Run the analysis
    analyze_chat_data(input_file, output_file)
    
    print("\nProcessing complete. Here's a preview of the output file:")
    # Display the first few rows of the result
    df_result = pd.read_csv(output_file)
    print(df_result.head())