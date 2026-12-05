from typing import Literal

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogHandler = Literal["console", "rich", "json", "null"]
# How the connection to the SMTP relay is encrypted: none, upgraded once connected (port 587), or from the start (465)
SmtpSecurity = Literal["none", "starttls", "tls"]
