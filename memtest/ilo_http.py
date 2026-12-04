"""Small helpers for talking HTTPS to the iLO."""
import ssl


def ssl_context(insecure):
    return ssl._create_unverified_context() if insecure else ssl.create_default_context()


def base_url(host, port):
    host = host.strip('[]')
    return f'https://[{host}]:{port}' if ':' in host else f'https://{host}:{port}'
