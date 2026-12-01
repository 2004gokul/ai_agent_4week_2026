FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN pip install --no-cache-dir --no-deps -e .

EXPOSE 8000
CMD ["python", "-m", "desk.cli", "serve", "--host", "0.0.0.0", "--port", "8000"]
