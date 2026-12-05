import os
from typing import Optional
import httpx

FIO_API_BASE = os.getenv("FIO_API_BASE", "https://rest.fnar.net")

# The StorageItem Type of ordinary stock, as opposed to BLOCKED or SHIPMENT.
SELLABLE_STORAGE_ITEM_TYPE = "INVENTORY"


class FIOClient:
    """Client for interacting with the FIO API."""

    def __init__(self, api_key: Optional[str] = None):
        self.base_url = FIO_API_BASE
        self.api_key = api_key
        self._client = httpx.AsyncClient(timeout=30.0)

    async def close(self) -> None:
        await self._client.aclose()

    def _get_headers(self) -> dict:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = self.api_key
        return headers

    async def _get(self, endpoint: str) -> Optional[dict | list]:
        """Make a GET request to the FIO API."""
        url = f"{self.base_url}{endpoint}"
        response = await self._client.get(url, headers=self._get_headers())

        if response.status_code == 200:
            return response.json()
        elif response.status_code == 204:
            return None  # No content / not found
        elif response.status_code == 401:
            raise FIOAuthError("Authentication failed - check API key")
        else:
            raise FIOError(f"FIO API error: {response.status_code}")

    async def _get_list(self, endpoint: str) -> list[dict]:
        """GET an endpoint that answers with a JSON array; no content is an empty list."""
        data = await self._get(endpoint)
        if not data:
            return []
        if not isinstance(data, list):
            raise FIOError(f"FIO answered {endpoint} with a {type(data).__name__}, not a list")
        return data

    async def _get_object(self, endpoint: str) -> Optional[dict]:
        """GET an endpoint that answers with a JSON object, or None for no content."""
        data = await self._get(endpoint)
        if data is not None and not isinstance(data, dict):
            raise FIOError(f"FIO answered {endpoint} with a {type(data).__name__}, not an object")
        return data

    # --- Public Endpoints (no auth required) ---

    async def get_all_materials(self) -> list[dict]:
        """Get all materials in the game."""
        return await self._get_list("/material/allmaterials")

    async def get_all_planets(self) -> list[dict]:
        """Get all planets in the game."""
        return await self._get_list("/planet/allplanets")

    async def get_exchange_all(self) -> list[dict]:
        """Get all exchange data with current prices."""
        return await self._get_list("/exchange/all")

    # --- Authenticated Endpoints ---

    async def get_user_sites(self, username: str) -> list[dict]:
        """Get user's sites with full building details."""
        return await self._get_list(f"/sites/{username}")

    async def get_user_info(self, username: str) -> Optional[dict]:
        """Get user info including company code/name."""
        return await self._get_object(f"/user/{username}")

    async def get_user_production(self, username: str) -> list[dict]:
        """Get user's production lines."""
        return await self._get_list(f"/production/{username}")

    async def get_user_storage(self, username: str) -> list[dict]:
        """Get user's storage (warehouses, base stores, ship stores, etc.)."""
        return await self._get_list(f"/storage/{username}")

    async def get_user_warehouses(self, username: str) -> list[dict]:
        """Get user's rented warehouse locations with names."""
        return await self._get_list(f"/sites/warehouses/{username}")

    async def get_key_owner(self) -> str:
        """
        Return the FIO username that this client's API key belongs to.

        GET /auth is the only FIO call that answers "whose key is this?". Every
        per-user data endpoint also succeeds for keys that have merely been
        granted permission on that user, so a successful data fetch says
        nothing about who the requester is.

        Raises FIOAuthError if FIO does not recognise the key.
        """
        response = await self._client.get(
            f"{self.base_url}/auth", headers=self._get_headers()
        )
        if response.status_code == 401:
            raise FIOAuthError("Authentication failed - check API key")
        if response.status_code != 200:
            raise FIOError(f"FIO API error: {response.status_code}")

        # FIO answers with the bare username as text/plain.
        owner = response.text.strip()
        if not owner:
            raise FIOError("FIO did not say who the API key belongs to")
        return owner


class FIOError(Exception):
    """Base exception for FIO API errors."""

    pass


class FIOAuthError(FIOError):
    """Authentication error with FIO API."""

    pass


# --- Helper functions ---


def extract_active_production(production_lines: list[dict]) -> set[str]:
    """
    Extract material tickers that the user is actually producing.

    Production lines have Orders with Outputs containing MaterialTicker.
    """
    materials = set()
    for line in production_lines:
        for order in line.get("Orders", []):
            for output in order.get("Outputs", []):
                ticker = output.get("MaterialTicker")
                if ticker:
                    materials.add(ticker)
    return materials


def extract_storage_locations(
    storages: list[dict],
    sites: list[dict],
    warehouses: Optional[list[dict]] = None,
    cx_station_names: Optional[set[str]] = None,
) -> list[dict]:
    """
    Extract storage locations with human-readable names.

    Args:
        storages: Raw storage data from /storage/{username}
        sites: Site data from /sites/{username} - maps SiteId to planet
        warehouses: Warehouse data from /sites/warehouses/{username} - maps StoreId to location
        cx_station_names: Set of CX station names from database (e.g., {"Moria Station", ...})

    Returns list of dicts with:
    - addressable_id: The FIO storage identifier
    - type: STORE, WAREHOUSE_STORE, etc.
    - name: Human-readable name (planet name or CX/warehouse location)
    - is_cx: True if this is a CX station warehouse
    - items: Dict of material_ticker -> amount

    Results are sorted: CX stations first (alphabetically), then planets (alphabetically)
    """
    warehouses = warehouses or []
    cx_station_names = cx_station_names or set()

    # Build a map of SiteId -> PlanetName from sites (for base STORE types)
    site_to_planet = {}
    for site in sites:
        site_id = site.get("SiteId")
        planet_name = site.get("PlanetName") or site.get("PlanetIdentifier")
        if site_id and planet_name:
            site_to_planet[site_id] = planet_name

    # Build a map of StorageId -> LocationName from warehouses (for WAREHOUSE_STORE types)
    storage_to_location = {}
    for wh in warehouses:
        store_id = wh.get("StoreId")
        location_name = wh.get("LocationName") or wh.get("LocationNaturalId")
        if store_id and location_name:
            storage_to_location[store_id] = location_name

    result = []
    for storage in storages:
        addressable_id = storage.get("AddressableId", "")
        storage_id = storage.get("StorageId", "")
        storage_type = storage.get("Type", "")
        storage_name = storage.get("Name")  # Some storages have explicit names

        # Try to find a human-readable name
        name = None

        # 1. Check if storage has an explicit name
        if storage_name:
            name = storage_name

        # 2. For WAREHOUSE_STORE, look up by StorageId in warehouses
        elif storage_type == "WAREHOUSE_STORE" and storage_id in storage_to_location:
            name = storage_to_location[storage_id]

        # 3. For STORE, look up by AddressableId (which equals SiteId for base stores)
        elif storage_type == "STORE" and addressable_id in site_to_planet:
            name = site_to_planet[addressable_id]

        # 4. Fallback to truncated ID
        if not name:
            name = addressable_id[:12] if addressable_id else "Unknown"

        # Check if this is a CX station
        is_cx = name in cx_station_names

        # Only real inventory counts as stock (domain rule R5). FIO's
        # StorageItem Type is INVENTORY, BLOCKED (blocked/reserved space) or
        # SHIPMENT (an in-transit shipment package); the last two are not
        # sellable stock. An item without a Type is not counted either.
        items: dict[str, int] = {}
        for item in storage.get("StorageItems", []):
            if item.get("Type") != SELLABLE_STORAGE_ITEM_TYPE:
                continue
            ticker = item.get("MaterialTicker")
            amount = item.get("MaterialAmount", 0)
            if ticker:
                items[ticker] = items.get(ticker, 0) + amount

        result.append({
            "addressable_id": addressable_id,
            "type": storage_type,
            "name": name,
            "is_cx": is_cx,
            "items": items,
        })

    # Sort: CX stations first, then by name, then base stores before warehouses
    # Sort key: (is_cx descending, name, type where STORE comes before WAREHOUSE_STORE)
    result.sort(key=lambda s: (
        0 if s["is_cx"] else 1,
        s["name"].lower(),
        0 if s["type"] == "STORE" else 1
    ))

    return result
