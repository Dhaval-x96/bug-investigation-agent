# docker/requests.Dockerfile
FROM python:3.12-slim

WORKDIR /repo
COPY . .

# editable install points to /repo, so at run time the mounted copy is used
RUN pip install --no-cache-dir -e ".[socks]"
RUN pip install --no-cache-dir -r requirements-dev.txt