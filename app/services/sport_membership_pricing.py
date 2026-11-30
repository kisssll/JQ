from calendar import monthrange
from dataclasses import dataclass
from datetime import date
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
    start = settings.get("proration_start_day")
    method = settings.get("proration_method")
    if current and start and today.day >= start:
        if method == "daily":
            amount *= Decimal(days - today.day + 1) / days
        elif method == "weekly":
            band = next(row for row in settings["proration_bands"] if row["start"] <= today.day <= row["end"])
            amount *= Decimal(band["numerator"]) / band["denominator"]
    return MembershipQuote(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), starts, ends, due)
