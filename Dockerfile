# Use the same Python version as our local environment
FROM python:3.14.4-slim

# Prevent Python from generating cache files
ENV PYTHONDONTWRITEBYTECODE=1

# Display application logs immediately
ENV PYTHONUNBUFFERED=1

# Set the working directory inside the container
WORKDIR /app

# Copy and install production dependencies
COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

# Copy the Rentory application
COPY . .

# Document the API port
EXPOSE 8000

# Start the Rentory API
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]