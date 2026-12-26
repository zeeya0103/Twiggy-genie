FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home app && chown -R app /srv
USER app
ENV HOST=0.0.0.0 PORT=8000 FORWARDED_ALLOW_IPS=*
EXPOSE 8000
CMD ["python", "run.py"]
