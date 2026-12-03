from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class MembershipQuote:
    amount: Decimal
    starts_on: date
    ends_on: date
    due_date: date | None

    def payload(self):
        return {"amount": format(self.amount, ".2f"), "startsOn": self.starts_on.isoformat(),
                "endsOn": self.ends_on.isoformat(), "dueDate": self.due_date.isoformat() if self.due_date else None}


def membership_quote(price: int, month: date, today: date, settings: dict) -> MembershipQuote:
    days = monthrange(month.year, month.month)[1]
    ends = month.replace(day=days)
    current = (today.year, today.month) == (month.year, month.month)
    starts = today if current else month
    due_day = settings.get("due_day")
    due = month.replace(day=due_day) if due_day else None
    if current and due and due < starts:
        due = None
    amount = Decimal(price)
    start = settings.get("proration_start_day") or 11
    method = settings.get("proration_method")
    if current and today.day >= start:
        if method == "daily":
            amount *= Decimal(days - today.day + 1) / days
        elif method == "weekly":
            band = next(row for row in settings["proration_bands"] if row["start"] <= today.day <= row["end"])
            amount *= Decimal(band["numerator"]) / band["denominator"]
    return MembershipQuote(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), starts, ends, due)


def membership_checkout_parts(price: int, today: date, settings: dict, *, include_next: bool | None = None) -> dict:
    month = today.replace(day=1)
    current = membership_quote(price, month, today, settings)
    start = settings.get("proration_start_day") or 11
    method = settings.get("proration_method")
    prorated = method in ("daily", "weekly") and today.day >= start
    base_price = format(Decimal(price), ".2f")
    part = {**current.payload(), "kind": method if prorated else "full", "cutoff": start - 1, "basePrice": base_price}
    if prorated and method == "daily":
        part.update(days=(current.ends_on - today).days + 1, monthDays=current.ends_on.day)
    elif prorated and method == "weekly":
        band = next(row for row in settings["proration_bands"] if row["start"] <= today.day <= row["end"])
        part.update(
            numerator=band["numerator"], denominator=band["denominator"],
            bandStart=month.replace(day=band["start"]).isoformat(),
            bandEnd=month.replace(day=min(band["end"], current.ends_on.day)).isoformat(),
        )
    parts = {month.strftime("%Y-%m"): part}
    add_next_month = include_next if include_next is not None else prorated and settings.get("include_next_month")
    if add_next_month:
        next_month = current.ends_on + timedelta(days=1)
        full = membership_quote(price, next_month, today, settings)
        parts[next_month.strftime("%Y-%m")] = {**full.payload(), "kind": "full", "basePrice": base_price}
    return parts
