FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY hrapp ./hrapp
COPY reguli.toml .env.example ./
ENV HR_DB=/app/data/hr.db HOST=0.0.0.0 PORT=8000 HR_NO_BROWSER=1
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["python", "-m", "hrapp"]
