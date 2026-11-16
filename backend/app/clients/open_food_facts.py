"""Open Food Facts: packaged foods by barcode. The only module that calls this service."""

import httpx

from app.clients.base import FoodData, IncompleteNutritionError, UpstreamError, to_number

KJ_PER_KCAL = 4.184


class OpenFoodFactsClient:
    BASE_URL = "https://world.openfoodfacts.org"
    FIELDS = "code,product_name,brands,nutriments,serving_quantity"

    def __init__(self, http: httpx.Client, user_agent: str) -> None:
        self._http = http
        self._headers = {"User-Agent": user_agent}

    def get_product(self, barcode: str) -> FoodData | None:
        """Return the product for a barcode, or None if Open Food Facts does not know it.

        Raises IncompleteNutritionError when the product exists but has no usable
        nutrition values, and UpstreamError when the service cannot be reached.
        """
        try:
            response = self._http.get(
                f"{self.BASE_URL}/api/v2/product/{barcode}",
                params={"fields": self.FIELDS},
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise UpstreamError("Open Food Facts could not be reached") from exc

        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise UpstreamError(f"Open Food Facts returned HTTP {response.status_code}")

        try:
            body = response.json()
        except ValueError as exc:
            raise UpstreamError("Open Food Facts returned an unreadable response") from exc

        if not isinstance(body, dict):
            raise UpstreamError("Open Food Facts returned an unexpected response")
        product = body.get("product")
        # status 1 means found; 0 means the barcode is not in the database.
        if body.get("status") not in (1, "1") or not isinstance(product, dict):
            return None

        return self._parse_product(barcode, product)

    @staticmethod
    def _parse_product(barcode: str, product: dict) -> FoodData:
        name = str(product.get("product_name") or "").strip() or f"Product {barcode}"
        nutriments = product.get("nutriments")
        if not isinstance(nutriments, dict):
            raise IncompleteNutritionError(name)

        kcal = to_number(nutriments.get("energy-kcal_100g"))
        if kcal is None:
            # Some products only carry energy in kilojoules.
            kilojoules = to_number(nutriments.get("energy-kj_100g"))
            kcal = round(kilojoules / KJ_PER_KCAL, 1) if kilojoules is not None else None
        protein = to_number(nutriments.get("proteins_100g"))
        carbs = to_number(nutriments.get("carbohydrates_100g"))
        fat = to_number(nutriments.get("fat_100g"))
        if kcal is None or protein is None or carbs is None or fat is None:
            raise IncompleteNutritionError(name)

        # "brands" is a comma-separated list; the first entry is the main brand.
        brand = str(product.get("brands") or "").split(",")[0].strip() or None
        serving = to_number(product.get("serving_quantity"))

        return FoodData(
            source="off",
            source_ref=barcode,
            name=name[:255],
            brand=brand[:255] if brand else None,
            kcal_100g=kcal,
            protein_100g=protein,
            carbs_100g=carbs,
            fat_100g=fat,
            default_serving_g=serving if serving else None,
        )
