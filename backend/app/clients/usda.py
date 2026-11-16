"""USDA FoodData Central: generic foods by name. The only module that calls this service.

The field mapping below follows the published API guide but has not yet been
checked against a live response from this project. When you first run it with a
real key, save a response as a test fixture and confirm the mapping.
"""

import httpx

from app.clients.base import FoodData, UpstreamError, to_number

# FoodData Central nutrient ids.
PROTEIN_ID = 1003
FAT_ID = 1004
CARBS_ID = 1005
# Energy in kcal. Foundation foods often lack 1008 and carry an Atwater value instead.
ENERGY_KCAL_IDS = (1008, 2048, 2047)
# The same nutrients by their older "nutrient number", used when no id is present.
NUMBER_TO_ID = {"203": 1003, "204": 1004, "205": 1005, "208": 1008, "958": 2048, "957": 2047}


class UsdaClient:
    BASE_URL = "https://api.nal.usda.gov/fdc/v1"
    # Lab-analysed generic foods, plus as-eaten dishes from the dietary survey.
    DATA_TYPES = ("Foundation", "SR Legacy", "Survey (FNDDS)")

    def __init__(self, http: httpx.Client, api_key: str) -> None:
        self._http = http
        # Sent as a header so the key never appears in URLs or logs.
        self._headers = {"X-Api-Key": api_key}

    def search(self, query: str, limit: int = 10) -> list[FoodData]:
        """Search generic foods by name. Foods without full nutrition values are left out."""
        try:
            response = self._http.post(
                f"{self.BASE_URL}/foods/search",
                json={"query": query, "dataType": list(self.DATA_TYPES), "pageSize": limit},
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise UpstreamError("USDA FoodData Central could not be reached") from exc

        if response.status_code in (401, 403):
            raise UpstreamError("USDA FoodData Central rejected the API key")
        if response.status_code == 429:
            raise UpstreamError("USDA FoodData Central rate limit reached")
        if response.status_code >= 400:
            raise UpstreamError(f"USDA FoodData Central returned HTTP {response.status_code}")

        try:
            body = response.json()
        except ValueError as exc:
            raise UpstreamError("USDA FoodData Central returned an unreadable response") from exc

        foods = body.get("foods") if isinstance(body, dict) else None
        if not isinstance(foods, list):
            return []

        results = []
        for food in foods:
            parsed = self._parse_food(food) if isinstance(food, dict) else None
            if parsed is not None:
                results.append(parsed)
        return results[:limit]

    @staticmethod
    def _nutrients_by_id(food: dict) -> dict[int, float]:
        """Map nutrient id to amount per 100 g, tolerating both response layouts."""
        by_id: dict[int, float] = {}
        for entry in food.get("foodNutrients") or []:
            if not isinstance(entry, dict):
                continue
            nested = entry.get("nutrient") if isinstance(entry.get("nutrient"), dict) else {}
            nutrient_id = entry.get("nutrientId") or nested.get("id")
            if nutrient_id is None:
                number = str(entry.get("nutrientNumber") or nested.get("number") or "")
                nutrient_id = NUMBER_TO_ID.get(number)
            amount = to_number(entry.get("value", entry.get("amount")))
            if isinstance(nutrient_id, int) and amount is not None:
                by_id.setdefault(nutrient_id, amount)
        return by_id

    @classmethod
    def _parse_food(cls, food: dict) -> FoodData | None:
        fdc_id = food.get("fdcId")
        name = str(food.get("description") or "").strip()
        if fdc_id is None or not name:
            return None

        nutrients = cls._nutrients_by_id(food)
        kcal = next((nutrients[i] for i in ENERGY_KCAL_IDS if i in nutrients), None)
        protein = nutrients.get(PROTEIN_ID)
        carbs = nutrients.get(CARBS_ID)
        fat = nutrients.get(FAT_ID)
        if kcal is None or protein is None or carbs is None or fat is None:
            return None

        return FoodData(
            source="usda",
            source_ref=str(fdc_id),
            name=name[:255],
            brand=None,
            kcal_100g=kcal,
            protein_100g=protein,
            carbs_100g=carbs,
            fat_100g=fat,
        )
