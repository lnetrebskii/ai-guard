"""Determine the public IP and its estimated IANA timezone."""

from ipaddress import ip_address
import json
from urllib.request import Request, urlopen


# The primary and fallback providers used by GeckIt's IPv4 and IPv6 checks.
IP_ENDPOINTS = (
    "https://api.ipify.org/",
    "https://checkip.amazonaws.com/",
    "https://api6.ipify.org/",
    "https://icanhazip.com/",
)
GEO_ENDPOINT = "https://get.geojs.io/v1/ip/geo"


def read_response(url):
    request = Request(url, headers={"User-Agent": "ai-guard", "Accept": "application/json, text/plain"})
    with urlopen(request, timeout=4) as response:
        return response.read(4096)


def public_ip():
    for endpoint in IP_ENDPOINTS:
        try:
            value = read_response(endpoint).decode("ascii").strip()
            address = ip_address(value)
            if address.is_global and not address.is_multicast and "%" not in value:
                return address
        except (OSError, ValueError):
            continue
    raise OSError("Не удалось определить внешний IP через ipify и резервные сервисы.")


def ip_location():
    address = public_ip()
    try:
        data = json.loads(read_response(f"{GEO_ENDPOINT}/{address}.json"))
        if ip_address(data["ip"]) != address:
            raise ValueError("GeoJS вернул другой IP.")
        timezone = data["timezone"]
        if not isinstance(timezone, str) or not timezone.strip():
            raise ValueError("GeoJS вернул пустой часовой пояс.")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise OSError(f"Не удалось определить часовой пояс для IP {address} через GeoJS.") from error
    return str(address), timezone.strip()
