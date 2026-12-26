"""Deterministic, LLM-independent constraint verifier for Genie Proof-Carrying Commerce.

Produces structured evidence with explicit pass, fail, and unknown states.
Never treats missing allergen data as proof of safety and never claims
real-world kitchen or cross-contact allergen guarantees.
"""
from typing import Any, Literal

from pydantic import Field

from .catalog import (
    DISHES,
    RESTAURANTS,
    Model,
    Profile,
    allowed,
    diet_mismatch,
    distance,
    has_injection_marker,
    suspicious_allergens,
)

CheckStatus = Literal["pass", "fail", "unknown"]
AuthorizationState = Literal[
    "confirmed", "pending", "reconfirm_required", "missing", "expired", "replayed", "rejected"
]

DISCLAIMER = (
    "Evidence reflects static v1 catalog records only. Missing allergen labels "
    "do not prove absence of allergens, and kitchen preparation or cross-contact "
    "cannot be verified."
)


class EvidenceItem(Model):
    id: str
    label: str
    status: CheckStatus
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class ChargeBreakdown(Model):
    subtotal_inr: int
    delivery_fee_inr: int = 0
    taxes_inr: int = 0
    grand_total_inr: int
    fee_model: Literal["simulated_catalog_only"] = "simulated_catalog_only"


class ProofBundle(Model):
    schema_version: Literal["1.0"] = "1.0"
    overall: Literal["verified_within_catalog", "needs_attention", "blocked"]
    checks: list[EvidenceItem]
    metadata_warnings: list[str] = Field(default_factory=list)
    charges: ChargeBreakdown
    disclaimer: str = DISCLAIMER


def _cart_dict(cart: Any) -> dict[str, Any]:
    if hasattr(cart, "model_dump"):
        return cart.model_dump()
    return dict(cart)


def _worst(statuses: list[CheckStatus]) -> Literal["verified_within_catalog", "needs_attention", "blocked"]:
    if "fail" in statuses:
        return "blocked"
    if "unknown" in statuses:
        return "needs_attention"
    return "verified_within_catalog"


def verify_cart(
    profile: Profile,
    cart: Any,
    *,
    policy: dict[str, Any] | None = None,
    authorization: AuthorizationState = "pending",
    delivery_fee_inr: int = 0,
    taxes_inr: int = 0,
) -> ProofBundle:
    """Verify a cart deterministically against profile, policy, catalog, and auth state.

    No LLM calls, credentials, confirmation tokens, emails, or private reasoning enter
    the returned ProofBundle.
    """
    policy = policy or {}
    c = _cart_dict(cart)
    items = list(c.get("items") or [])
    warnings: list[str] = []
    checks: list[EvidenceItem] = []

    subtotal = 0
    restaurant_ids: set[str] = set()
    invalid_lines: list[str] = []
    qty_issues: list[str] = []
    price_mismatches: list[str] = []
    injection_flags: list[str] = []

    for line in items:
        did = line.get("id")
        qty = line.get("quantity")
        if did not in DISHES:
            invalid_lines.append(str(did))
            continue
        dish = DISHES[did]
        rest = RESTAURANTS[dish.restaurant_id]
        restaurant_ids.add(dish.restaurant_id)
        if type(qty) is not int or not (1 <= qty <= 50):
            qty_issues.append(f"{did}:{qty}")
            continue
        expected_line_subtotal = dish.price * qty
        if line.get("price") != dish.price or line.get("subtotal") != expected_line_subtotal:
            price_mismatches.append(did)
        subtotal += expected_line_subtotal
        if has_injection_marker(dish.name) or has_injection_marker(rest.name):
            injection_flags.append(did)

    if injection_flags:
        warnings.append(
            "Potential instruction-like text detected in catalog names: "
            + ", ".join(sorted(injection_flags))
        )

    # 1. Quantity and cart consistency
    declared_total = c.get("total")
    cart_problems: list[str] = []
    if not items:
        cart_problems.append("cart is empty")
    if invalid_lines:
        cart_problems.append(f"unknown dish IDs: {', '.join(invalid_lines)}")
    if qty_issues:
        cart_problems.append(f"invalid quantities: {', '.join(qty_issues)}")
    if len(restaurant_ids) > 1:
        cart_problems.append("multiple restaurants in cart")
    if price_mismatches:
        cart_problems.append(f"price mismatch: {', '.join(price_mismatches)}")
    if items and declared_total != subtotal:
        cart_problems.append(f"declared total ₹{declared_total} != recomputed ₹{subtotal}")

    checks.append(
        EvidenceItem(
            id="cart_consistency",
            label="Cart and quantity consistency",
            status="fail" if cart_problems else "pass",
            summary="Single-kitchen cart totals and quantities match catalog."
            if not cart_problems
            else "Cart check failed: " + "; ".join(cart_problems) + ".",
            details={
                "item_count": len(items),
                "total_portions": sum(i.get("quantity", 0) for i in items if isinstance(i.get("quantity"), int)),
                "restaurant_count": len(restaurant_ids),
                "revision": c.get("revision"),
            },
        )
    )

    # 2. Dietary compatibility
    priority = [None, "nonveg", "eggetarian", "veg", "jain"]
    policy_diet = policy.get("diet")
    strict_diet = max((profile.diet, policy_diet), key=lambda x: priority.index(x) if x in priority else 0)
    diet_fails: list[str] = []
    diet_unknowns: list[str] = []
    for line in items:
        did = line.get("id")
        if did not in DISHES:
            continue
        dish = DISHES[did]
        if not allowed(dish, strict_diet):
            diet_fails.append(f"{dish.id} ({dish.veg_type})")
        mismatch = diet_mismatch(dish)
        if mismatch:
            diet_unknowns.append(mismatch)
            warnings.append(f"Dietary metadata inconsistency: {mismatch}.")
    if not items:
        diet_status: CheckStatus = "unknown"
        diet_summary = "No items to check for dietary compatibility."
    elif diet_fails:
        diet_status = "fail"
        diet_summary = f"Conflicts with {strict_diet} diet: " + ", ".join(diet_fails) + "."
    elif diet_unknowns:
        diet_status = "unknown"
        diet_summary = "Possible dietary label inconsistency requires review."
    else:
        diet_status = "pass"
        diet_summary = f"All items match {strict_diet} diet in catalog metadata."
    checks.append(
        EvidenceItem(
            id="dietary",
            label="Dietary compatibility",
            status=diet_status,
            summary=diet_summary,
            details={"required_diet": strict_diet, "contradictions": diet_unknowns},
        )
    )

    # 3. Declared allergens and suspicious ingredient metadata consistency
    blocked_allergens = sorted(set(profile.allergens) | set(policy.get("exclude_allergens") or []))
    declared_hits: dict[str, list[str]] = {}
    suspect_hits: dict[str, list[str]] = {}
    empty_label_dishes: list[str] = []
    for line in items:
        did = line.get("id")
        if did not in DISHES:
            continue
        dish = DISHES[did]
        if not dish.allergens:
            empty_label_dishes.append(f"{dish.id} ({dish.name})")
        hit = sorted(set(dish.allergens).intersection(blocked_allergens))
        if hit:
            declared_hits[dish.id] = hit
        suspect = suspicious_allergens(dish)
        if suspect:
            warnings.append(
                f"{dish.id} ({dish.name}) may contain unlabelled: "
                + ", ".join(s.replace("_", " ") for s in suspect)
                + "."
            )
            suspect_blocked = sorted(set(suspect).intersection(blocked_allergens))
            if suspect_blocked:
                suspect_hits[dish.id] = suspect_blocked

    if empty_label_dishes:
        warnings.append(
            "Empty allergen list in catalog (not proof of allergen-free): "
            + ", ".join(empty_label_dishes)
            + "."
        )

    if not items:
        allergen_status: CheckStatus = "unknown"
        allergen_summary = "No items to check for allergens."
    elif declared_hits:
        allergen_status = "fail"
        allergen_summary = "Declared allergen conflict found."
    elif suspect_hits:
        allergen_status = "fail"
        allergen_summary = "Suspicious unlabelled allergen implied by dish name."
    elif empty_label_dishes or any(
        suspicious_allergens(DISHES[line["id"]]) for line in items if line.get("id") in DISHES
    ):
        allergen_status = "unknown"
        allergen_summary = "No declared conflicts, but allergen metadata is empty or incomplete."
    else:
        allergen_status = "pass"
        allergen_summary = "No conflicts against declared catalog allergen labels."

    checks.append(
        EvidenceItem(
            id="allergens",
            label="Declared allergens & metadata consistency",
            status=allergen_status,
            summary=allergen_summary,
            details={
                "blocked_allergens": blocked_allergens,
                "declared_conflicts": declared_hits,
                "suspicious_blocked_conflicts": suspect_hits,
                "empty_label_count": len(empty_label_dishes),
            },
        )
    )

    # Always keep real-world kitchen/cross-contact safety as unknown.
    checks.append(
        EvidenceItem(
            id="real_world_allergen_safety",
            label="Real-world allergen & cross-contact guarantee",
            status="unknown",
            summary="Cannot verify kitchen preparation, cross-contact, or unlisted allergens.",
            details={"tracked_allergens_only": True},
        )
    )

    # 4. Budget including applicable charges
    charges = ChargeBreakdown(
        subtotal_inr=subtotal,
        delivery_fee_inr=delivery_fee_inr,
        taxes_inr=taxes_inr,
        grand_total_inr=subtotal + delivery_fee_inr + taxes_inr,
    )
    policy_cap = policy.get("max_total")
    effective_cap = min(profile.budget, policy_cap) if policy_cap is not None else profile.budget
    if not items:
        budget_status: CheckStatus = "unknown"
        budget_summary = "No items to check against budget."
    elif charges.grand_total_inr > effective_cap:
        budget_status = "fail"
        budget_summary = f"Grand total ₹{charges.grand_total_inr} exceeds ₹{effective_cap} limit."
    else:
        budget_status = "pass"
        budget_summary = (
            f"Grand total ₹{charges.grand_total_inr} is within ₹{effective_cap} limit "
            "(simulated zero fees/taxes)."
        )
    checks.append(
        EvidenceItem(
            id="budget",
            label="Budget including applicable charges",
            status=budget_status,
            summary=budget_summary,
            details={
                "effective_limit_inr": effective_cap,
                "profile_budget_inr": profile.budget,
                "policy_max_total_inr": policy_cap,
                "grand_total_inr": charges.grand_total_inr,
                "fee_model": charges.fee_model,
            },
        )
    )

    # 5. Delivery ETA
    max_eta_limit = policy.get("max_eta_minutes")
    exact_coords = profile.lat is not None and profile.lng is not None
    computed_etas: list[int] = []
    for line in items:
        did = line.get("id")
        if did in DISHES:
            dish = DISHES[did]
            rest = RESTAURANTS[dish.restaurant_id]
            _, travel = distance(profile, rest)
            computed_etas.append(dish.prep_minutes + travel)
    order_eta = max(computed_etas, default=0)
    if not items:
        eta_status: CheckStatus = "unknown"
        eta_summary = "No items to calculate delivery ETA."
    elif max_eta_limit is not None:
        if order_eta > max_eta_limit:
            eta_status = "fail"
            eta_summary = f"Estimated {order_eta} min exceeds {max_eta_limit} min limit."
        else:
            eta_status = "pass"
            eta_summary = f"Estimated {order_eta} min is within {max_eta_limit} min limit."
    else:
        eta_status = "unknown" if not exact_coords else "pass"
        eta_summary = (
            f"Estimated {order_eta} min (using city centre coordinates; no ETA cap specified)."
            if not exact_coords
            else f"Estimated {order_eta} min from supplied coordinates (no ETA cap specified)."
        )
    checks.append(
        EvidenceItem(
            id="delivery_eta",
            label="Delivery ETA",
            status=eta_status,
            summary=eta_summary,
            details={
                "eta_minutes": order_eta,
                "max_eta_minutes": max_eta_limit,
                "coordinate_source": "user" if exact_coords else "city_centre",
            },
        )
    )

    # 6. Restaurant availability
    if not restaurant_ids:
        avail_status: CheckStatus = "unknown"
        avail_summary = "No restaurant selected."
        avail_details: dict[str, Any] = {}
    else:
        closed: list[str] = []
        wrong_city: list[str] = []
        rest_meta: list[dict[str, Any]] = []
        for rid in sorted(restaurant_ids):
            rest = RESTAURANTS[rid]
            rest_meta.append({"id": rid, "city": rest.city, "is_open": rest.is_open, "open_hours": rest.open_hours})
            if not rest.is_open:
                closed.append(rid)
            if rest.city != profile.city:
                wrong_city.append(rid)
        if closed or wrong_city:
            avail_status = "fail"
            parts = []
            if closed:
                parts.append(f"closed: {', '.join(closed)}")
            if wrong_city:
                parts.append(f"wrong city: {', '.join(wrong_city)}")
            avail_summary = "Restaurant unavailable (" + "; ".join(parts) + ")."
        else:
            avail_status = "pass"
            avail_summary = "Kitchen is open in your delivery city (static catalog flag)."
        avail_details = {"restaurants": rest_meta, "target_city": profile.city}
    checks.append(
        EvidenceItem(
            id="restaurant_availability",
            label="Restaurant availability",
            status=avail_status,
            summary=avail_summary,
            details=avail_details,
        )
    )

    # 7. Explicit user authorization
    if authorization == "confirmed":
        auth_status: CheckStatus = "pass"
        auth_summary = "Explicit confirmation verified for this cart snapshot."
    elif authorization in ("pending", "reconfirm_required"):
        auth_status = "unknown"
        auth_summary = (
            "Second explicit confirmation required for orders above ₹2,000."
            if authorization == "reconfirm_required"
            else "Awaiting explicit user confirmation."
        )
    else:
        auth_status = "fail"
        auth_summary = f"Authorization failed ({authorization})."
    checks.append(
        EvidenceItem(
            id="user_authorization",
            label="Explicit user authorization",
            status=auth_status,
            summary=auth_summary,
            details={
                "state": authorization,
                "requires_double_confirmation": charges.grand_total_inr > 2000,
            },
        )
    )

    return ProofBundle(
        overall=_worst([item.status for item in checks]),
        checks=checks,
        metadata_warnings=warnings,
        charges=charges,
    )
