"""Compare a QuantConnect closed-trades CSV with the V1.2 local ledger."""

from argparse import ArgumentParser
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import math
import re
import sys


def normalized(name):
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def money(value):
    value = value.strip().replace("$", "").replace(",", "")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError("P&L and fees must be finite")
    return number


def timestamp(value):
    iso = value.strip().replace(" UTC", "+00:00").replace("Z", "+00:00")
    iso = re.sub(r"(?<=:\d\d)\.(\d+)", lambda match: "." + match[1][:6].ljust(6, "0"), iso, count=1)
    stamp = datetime.fromisoformat(iso)
    return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp()


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        names = {normalized(name): name for name in (reader.fieldnames or [])}

        def column(*aliases):
            return next((names[key] for key in aliases if key in names), None)

        entry = column("entrytime", "entrydate", "entrytimestamp", "opentime")
        exit_time = column("exittime", "exitdate", "exittimestamp", "closetime")
        direction = column("direction", "side", "tradetype")
        net = column("netpnlusd", "netpnl", "netprofit", "netprofitloss")
        gross = column("pl", "pnl", "profitloss", "profitlossusd", "grosspnlusd", "grossprofit")
        fees = column("totalfees", "fees", "fee", "commission", "commissions")
        if not all((entry, exit_time, direction, net or gross)):
            raise ValueError(f"{path}: expected a closed-trades CSV with entry, exit, direction and P&L")
        rows = [(reader.line_num, row) for row in reader]
        directions = {(row[direction] or "").strip() for _, row in rows}
        lean_enum = bool(directions & {"0", "0.0"}) and not directions & {"-1", "-1.0"}
        longs = {"long", "buy", "+1"} | ({"0", "0.0"} if lean_enum else {"1", "1.0"})
        shorts = {"short", "sell", "-1", "-1.0"} | ({"1", "1.0"} if lean_enum else set())
        trades = []
        for line, row in rows:
            try:
                start = timestamp(row[entry])
                if timestamp(row[exit_time]) < start:
                    raise ValueError("exit precedes entry")
                side = row[direction].strip().lower()
                if side in longs:
                    side = 1
                elif side in shorts:
                    side = -1
                else:
                    raise ValueError(f"unknown direction: {side!r}")
                pnl = money(row[net or gross])
                if not net and fees:
                    pnl -= abs(money(row[fees]))
                trades.append((start, side, pnl))
            except (AttributeError, TypeError, ValueError, InvalidOperation) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
    return sorted(trades, key=lambda trade: trade[0])


def match(local, qc, tolerance):
    """Maximize ordered one-to-one matches, then minimize timestamp error."""
    empty = (0, 0.0, 0)
    previous = [empty] * (len(qc) + 1)
    for start, side, _ in local:
        current = [empty]
        for j, (other, other_side, _) in enumerate(qc, 1):
            best = max(previous[j], current[-1], key=lambda row: row[:2])
            gap = abs(start - other)
            if gap <= tolerance:
                count, score, same = previous[j - 1]
                candidate = (count + 1, score - gap, same + (side == other_side))
                if candidate[:2] > best[:2]:
                    best = candidate
            current.append(best)
        previous = current
    count, _, same = previous[-1]
    return count, same


def verify(local, qc, tolerance):
    if not local:
        raise ValueError("local reference has no closed trades")
    local_pnl = sum(trade[2] for trade in local)
    qc_pnl = sum(trade[2] for trade in qc)
    if not local_pnl:
        raise ValueError("local net profit is zero; relative profit difference is undefined")
    matched, same = match(local, qc, tolerance)
    count_diff = Decimal(abs(len(qc) - len(local))) / len(local)
    profit_diff = abs(qc_pnl - local_pnl) / abs(local_pnl)
    direction_rate = Decimal(same) / len(local)
    print(f"Local: {len(local)} trades, net USD {local_pnl:,.2f}")
    print(f"QC:    {len(qc)} trades, net USD {qc_pnl:,.2f}")
    print(f"Time matches: {matched}/{len(local)} (±{tolerance / 60:g} min); same direction: {same}/{len(local)}")
    print(f"{'V1.2 Gate 4 metric':<27} {'Actual':>9}  {'Required':>9}  Result")
    checks = (
        ("Trade count difference", count_diff, "<= 5%", count_diff <= Decimal(".05")),
        ("Net profit difference", profit_diff, "<= 15%", profit_diff <= Decimal(".15")),
        ("Same-direction fill match", direction_rate, ">= 90%", direction_rate >= Decimal(".90")),
    )
    for name, actual, threshold, passed in checks:
        print(f"{name:<27} {actual:>9.2%}  {threshold:>9}  {'PASS' if passed else 'FAIL'}")
    passed = all(check[3] for check in checks)
    print(f"Gate 4: {'PASS' if passed else 'FAIL'}")
    return passed


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--local", required=True)
    parser.add_argument("--qc", required=True)
    parser.add_argument("--tolerance-minutes", type=float, default=5.0)
    args = parser.parse_args()
    if not math.isfinite(args.tolerance_minutes) or args.tolerance_minutes < 0:
        parser.error("--tolerance-minutes must be finite and nonnegative")
    try:
        return 0 if verify(load(args.local), load(args.qc), args.tolerance_minutes * 60) else 1
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Gate 4: FAIL ({exc})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
