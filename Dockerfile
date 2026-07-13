# Use the official lightweight Python image
FROM python:3.11-slim

# Set the working directory in the container
WORKDIR /app

# Copy the requirements file into the container
COPY requirements.txt .

# Install the dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code
COPY . .

# Expose the port the app runs on (platforms inject $PORT at runtime)
EXPOSE 8000

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV ENVIRONMENT=production

# Run via uvicorn. Shell form so ${PORT} (injected by Railway/Render/Fly) expands.
# --proxy-headers + --forwarded-allow-ips make the app trust the platform's
# TLS-terminating proxy: without them the production HTTPS redirect loops and
# rate limiting sees every request as the proxy's IP.
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips="*"
