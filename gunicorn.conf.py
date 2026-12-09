from config import log_level, web_server_settings


settings = web_server_settings()
bind = settings["bind"]
workers = settings["workers"]
timeout = settings["timeout"]
graceful_timeout = settings["graceful_timeout"]
forwarded_allow_ips = settings["forwarded_allow_ips"]
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
forwarder_headers = ""
preload_app = False
# This service is managed by its container and needs no control socket.
control_socket_disable = True
loglevel = log_level().lower()
errorlog = "-"
accesslog = "-"
# Omit request paths, query parameters, headers, and client identifiers.
access_log_format = '{"event":"http_request","status":%(s)s,"duration_us":%(D)s}'
