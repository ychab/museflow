from typing import Literal

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogHandler = Literal["console", "rich", "json", "null"]
# Where the uploaded files go: a directory, or a bucket of any service speaking the S3 API
FileStorageBackend = Literal["local", "s3"]
# How the connection to the SMTP relay is encrypted: none, upgraded once connected (port 587), or from the start (465)
SmtpSecurity = Literal["none", "starttls", "tls"]
