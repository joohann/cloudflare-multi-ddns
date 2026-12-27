"""Data update coordinator for the Cloudflare Multi Dynamic DNS integration."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import history as history_mod
from .api import CloudflareApiError, CloudflareAuthError, CloudflareClient
from .const import (
    CONF_API_TOKEN,
    CONF_DOMAIN_NAME,
    CONF_NOTIFY_EVENT,
    CONF_NOTIFY_PERSISTENT,
    CONF_NOTIFY_TARGETS,
    CONF_RECORD_NAME,
    CONF_RECORD_TYPE,
    CONF_RECORDS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_NOTIFY_EVENT,
    DEFAULT_NOTIFY_PERSISTENT,
    DEFAULT_NOTIFY_TARGETS,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DOMAIN,
    EVENT_DNS_UPDATED,
    HISTORY_LENGTH,
    INTEGRATION_NAME,
    IPV4_LOOKUP_URLS,
    IPV6_LOOKUP_URLS,
    PANEL_FOLDER,
    STATUS_ERROR,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_UPDATED,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .panel_data import fqdn, record_key
from .texts import Texts

_LOGGER = logging.getLogger(__name__)

# Kept for the sensor platform, which imported this name before the key
# moved to panel_data.
_record_key = record_key

# Which address a record type holds.
ADDRESS_FAMILY = {"A": "IPv4", "AAAA": "IPv6"}

TRANSLATIONS = Path(__file__).parent / PANEL_FOLDER / "translations"


def _history_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry_id}")


async def async_remove_history(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the stored history of an account that was removed."""
    await _history_store(hass, entry_id).async_remove()


class CloudflareDnsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that checks the external IP and updates Cloudflare records."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        minutes = entry.options.get(
            CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self._session = async_get_clientsession(hass)
        self.client = CloudflareClient(
            hass,
            self._session,
            entry.data[CONF_API_TOKEN],
        )
        # History of external IPs and per-record IPs, kept across restarts.
        self._store = _history_store(hass, entry.entry_id)
        self.ip_history: dict[str, Any] = {}
        self.record_history: dict[str, Any] = {}

    @property
    def records(self) -> list[dict[str, str]]:
        """Return the configured records (domain / name / record_type)."""
        return self.entry.options.get(CONF_RECORDS, [])

    async def async_load_history(self) -> None:
        """Load the stored IP history; call once before the first refresh."""
        stored = await self._store.async_load() or {}
        self.ip_history = stored.get("ip_history", {})
        self.record_history = stored.get("record_history", {})
        history_mod.trim(self.ip_history, HISTORY_LENGTH)
        history_mod.trim(self.record_history, HISTORY_LENGTH)

    async def _async_save_history(self) -> None:
        await self._store.async_save(
            {"ip_history": self.ip_history, "record_history": self.record_history}
        )

    async def _notify_updated(
        self, domain: str, name: str, rtype: str, old_ip: str | None, new_ip: str
    ) -> None:
        """Notify the user that a DNS record was updated, per options."""
        options = self.entry.options
        record_label = fqdn(domain, name)
        texts = await self.hass.async_add_executor_job(
            Texts.load, TRANSLATIONS, self.hass.config.language
        )
        title = texts.t("notification_title", name=INTEGRATION_NAME)
        values = {"record": record_label, "type": rtype, "new_ip": new_ip}
        message = (
            texts.t("notification_message_was", old_ip=old_ip, **values)
            if old_ip
            else texts.t("notification_message", **values)
        )

        if options.get(CONF_NOTIFY_EVENT, DEFAULT_NOTIFY_EVENT):
            self.hass.bus.async_fire(
                EVENT_DNS_UPDATED,
                {
                    "domain": domain,
                    "name": name,
                    "type": rtype,
                    "old_ip": old_ip,
                    "new_ip": new_ip,
                },
            )

        if options.get(CONF_NOTIFY_PERSISTENT, DEFAULT_NOTIFY_PERSISTENT):
            persistent_notification.async_create(
                self.hass,
                message,
                title=title,
                notification_id=f"{DOMAIN}_{record_key(domain, name, rtype)}",
            )

        for target in options.get(CONF_NOTIFY_TARGETS, DEFAULT_NOTIFY_TARGETS):
            try:
                await self.hass.services.async_call(
                    "notify",
                    target,
                    {"message": message, "title": title},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001 - one bad target shouldn't break the rest
                _LOGGER.warning(
                    "Could not send a notification through notify.%s: %s", target, err
                )

    async def _async_lookup_ip(self, urls: list[str]) -> str | None:
        for url in urls:
            try:
                async with self._session.get(url, timeout=10) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
                    ip = data.get("ip")
                    if ip:
                        return ip
            except Exception as err:  # noqa: BLE001 - best effort, try next url
                _LOGGER.debug("IP lookup via %s failed: %s", url, err)
        return None

    def _with_history(
        self, ipv4: str | None, ipv6: str | None, results: dict[str, Any]
    ) -> dict[str, Any]:
        """Merge the tracked history into the data exposed to the entities."""
        for key, record in results.items():
            entry = history_mod.state(self.record_history, key)
            record["previous_ip"] = entry["previous"]
            record["previous_changed_at"] = entry["changed_at"]
            # Record history is only written on an update, so this keeps the
            # time of the last one visible after the check that made it.
            record.setdefault("last_updated", entry["changed_at"])

        data: dict[str, Any] = {"ipv4": ipv4, "ipv6": ipv6, "records": results}
        for ip_type in ("ipv4", "ipv6"):
            entry = history_mod.state(self.ip_history, ip_type)
            data[f"{ip_type}_previous"] = entry["previous"]
            data[f"{ip_type}_changed_at"] = entry["changed_at"]
        return data

    async def _async_update_data(self) -> dict[str, Any]:
        records = self.records
        now = dt_util.utcnow().isoformat()

        # Both families are always looked up, so the address sensors work no
        # matter which record types are configured.
        ipv4, ipv6 = await asyncio.gather(
            self._async_lookup_ip(IPV4_LOOKUP_URLS),
            self._async_lookup_ip(IPV6_LOOKUP_URLS),
        )
        addresses = {"A": ipv4, "AAAA": ipv6}
        if self._track_ips(ipv4, ipv6, now):
            await self._async_save_history()

        if not records:
            # Without records we still report the external IP, so the sensors
            # stay useful for anyone who only wants to watch their IP.
            return self._with_history(ipv4, ipv6, {})

        # One missing family only affects its own records; with none of the
        # needed addresses known there is nothing left to do.
        needed = {r[CONF_RECORD_TYPE] for r in records}
        if not any(addresses[rtype] for rtype in needed):
            families = " or ".join(ADDRESS_FAMILY[rtype] for rtype in sorted(needed))
            raise UpdateFailed(f"Could not determine external {families} address")

        # Cloudflare writes through a zone id, so the names the user config
        # holds are resolved to ids once per cycle.
        try:
            zones = await self.client.async_list_zones()
        except CloudflareAuthError as err:
            raise UpdateFailed(f"Cloudflare authentication failed: {err}") from err
        except CloudflareApiError as err:
            raise UpdateFailed(f"Could not fetch Cloudflare zones: {err}") from err
        zone_ids = {z["name"]: z["id"] for z in zones}

        # Group requested records by zone to minimise GET calls.
        domains: dict[str, list[dict[str, str]]] = {}
        for rec in records:
            domains.setdefault(rec[CONF_DOMAIN_NAME], []).append(rec)

        results: dict[str, Any] = {}
        records_changed = False

        for domain, recs in domains.items():
            zone_id = zone_ids.get(domain)
            if zone_id is None:
                _LOGGER.warning(
                    "Zone '%s' not found in this Cloudflare account (or the API "
                    "token has no access to it)",
                    domain,
                )
                for rec in recs:
                    key = record_key(
                        domain, rec[CONF_RECORD_NAME], rec[CONF_RECORD_TYPE]
                    )
                    results[key] = {
                        "domain": domain,
                        "name": rec[CONF_RECORD_NAME],
                        "type": rec[CONF_RECORD_TYPE],
                        "ip": None,
                        "status": STATUS_ERROR,
                        "error": "zone not found or not accessible",
                    }
                continue

            try:
                entries = await self.client.async_list_dns_records(zone_id)
            except CloudflareApiError as err:
                for rec in recs:
                    key = record_key(
                        domain, rec[CONF_RECORD_NAME], rec[CONF_RECORD_TYPE]
                    )
                    results[key] = {
                        "domain": domain,
                        "name": rec[CONF_RECORD_NAME],
                        "type": rec[CONF_RECORD_TYPE],
                        "ip": None,
                        "status": STATUS_ERROR,
                        "error": str(err),
                        "zone_id": zone_id,
                    }
                continue

            for rec in recs:
                name = rec[CONF_RECORD_NAME]
                rtype = rec[CONF_RECORD_TYPE]
                key = record_key(domain, name, rtype)
                full_name = fqdn(domain, name)
                desired_ip = addresses[rtype]

                match = next(
                    (
                        e
                        for e in entries
                        if e.get("name") == full_name and e.get("type") == rtype
                    ),
                    None,
                )

                if match is None:
                    _LOGGER.warning(
                        "No existing %s record named '%s' found in Cloudflare zone "
                        "'%s' - create it once in the Cloudflare dashboard, it "
                        "will then be kept up to date automatically",
                        rtype,
                        full_name,
                        domain,
                    )
                    results[key] = {
                        "domain": domain,
                        "name": name,
                        "type": rtype,
                        "ip": desired_ip,
                        "status": STATUS_NOT_FOUND,
                        "zone_id": zone_id,
                    }
                    continue

                # proxied and ttl are reported, never written: the dashboard
                # stays in charge of everything except the address itself.
                common = {
                    "domain": domain,
                    "name": name,
                    "type": rtype,
                    "zone_id": zone_id,
                    "record_id": match.get("id"),
                    "proxied": match.get("proxied"),
                    "ttl": match.get("ttl"),
                }

                if desired_ip is None:
                    # Leave the record alone and say why; the others go on.
                    results[key] = {
                        **common,
                        "ip": match.get("content"),
                        "status": STATUS_ERROR,
                        "error": f"Could not determine external {ADDRESS_FAMILY[rtype]} address",
                    }
                    continue

                if match.get("content") == desired_ip:
                    results[key] = {**common, "ip": desired_ip, "status": STATUS_OK}
                    continue

                try:
                    await self.client.async_update_dns_record(
                        zone_id, match["id"], desired_ip
                    )
                except CloudflareApiError as err:
                    _LOGGER.error(
                        "Failed to update %s record '%s' in zone '%s': %s",
                        rtype,
                        full_name,
                        domain,
                        err,
                    )
                    results[key] = {
                        **common,
                        "ip": match.get("content"),
                        "status": STATUS_ERROR,
                        "error": str(err),
                    }
                else:
                    _LOGGER.info(
                        "Updated %s record '%s' in zone '%s' to %s",
                        rtype,
                        full_name,
                        domain,
                        desired_ip,
                    )
                    await self._notify_updated(
                        domain, name, rtype, match.get("content"), desired_ip
                    )
                    # What Cloudflare had before is known, so the very first
                    # update already has a previous address to show.
                    history_mod.record_change(
                        self.record_history, key, match.get("content"), now, HISTORY_LENGTH
                    )
                    if history_mod.record_change(
                        self.record_history, key, desired_ip, now, HISTORY_LENGTH
                    ):
                        records_changed = True
                    results[key] = {
                        **common,
                        "ip": desired_ip,
                        "status": STATUS_UPDATED,
                        "last_updated": now,
                    }

        if records_changed:
            await self._async_save_history()

        return self._with_history(ipv4, ipv6, results)

    def _track_ips(self, ipv4: str | None, ipv6: str | None, now: str) -> bool:
        """Record both addresses; True when either of them changed."""
        changed_v4 = history_mod.record_change(
            self.ip_history, "ipv4", ipv4, now, HISTORY_LENGTH
        )
        changed_v6 = history_mod.record_change(
            self.ip_history, "ipv6", ipv6, now, HISTORY_LENGTH
        )
        return changed_v4 or changed_v6
