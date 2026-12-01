import argparse
import asyncio
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any, Protocol, cast

import gel
import numpy as np

from nanapi.database.default.client_get_by_username import client_get_by_username
from nanapi.database.wrapped.wrapped_get_conditional_stats import wrapped_get_conditional_stats
from nanapi.database.wrapped.wrapped_get_drop_stats import wrapped_get_drop_stats
from nanapi.database.wrapped.wrapped_get_free_stats import wrapped_get_free_stats
from nanapi.database.wrapped.wrapped_get_reroll_stats import wrapped_get_reroll_stats
from nanapi.database.wrapped.wrapped_get_roll_stats import wrapped_get_roll_stats
from nanapi.database.wrapped.wrapped_get_trade_stats import wrapped_get_trade_stats
from nanapi.database.wrapped.wrapped_get_wasabi_messages import wrapped_get_wasabi_messages
from nanapi.settings import TZ
from nanapi.utils.clients import get_edgedb
from nanapi.utils.wrapped.waicolle import CONDITIONAL_PATTERN, WASABI_PATTERN

PERCENTILES = (10, 25, 50, 75, 90)


class _MessageRow(Protocol):
    author_id: str
    timestamp: datetime
    content: str
    reactor_count: int


class _Participant(Protocol):
    discord_id: str


class _Media(Protocol):
    duration: int | None


class _Projection(Protocol):
    medias: Sequence[_Media]


class _EventRow(Protocol):
    participants: Sequence[_Participant]
    projection: _Projection | None


class _WordleRow(Protocol):
    content: str


class _PlayerRow(Protocol):
    discord_id: str


def _format_percentiles(
    label: str,
    values: Sequence[float | int],
    *,
    precision: int = 0,
    suffix: str = '',
) -> str:
    n = len(values)
    if n == 0:
        return f'{label:<28} N=0'

    arr = np.asarray(values, dtype=float)
    pcts = cast(list[float], np.percentile(arr, PERCENTILES).tolist())
    fmt = f'.{precision}f'
    parts = [f'P{p}={val:{fmt}}{suffix}' for p, val in zip(PERCENTILES, pcts)]
    return f'{label:<28} N={n:<4} ' + ', '.join(parts)


async def _query(db: gel.AsyncIOClient, query: str, **kwargs: object) -> list[object]:
    query_fn = cast(Any, db).query
    return await query_fn(query, **kwargs)


async def _collect_message_and_emote_stats(
    db: gel.AsyncIOClient,
    start: datetime,
    end: datetime,
) -> tuple[list[int], list[int], list[int], list[float], list[float], list[float]]:
    raw_rows = await _query(
        db,
        """
        SELECT discord::Message {
            author_id,
            timestamp,
            content,
            reactor_count := count(distinct (
                select .reactions filter .user_id != .message.author_id
            ).user_id),
        }
        FILTER .timestamp >= <datetime>$s
          AND .timestamp < <datetime>$e
          AND (json_get(.data, 'author', 'bot') ?? <json>false) != <json>true
        """,
        s=start,
        e=end,
    )
    rows = cast(list[_MessageRow], raw_rows)

    msg_counts: Counter[str] = Counter()
    top_reactor_counts: dict[str, int] = {}
    emote_counts: Counter[str] = Counter()
    by_author_day: dict[str, dict[date, list[datetime]]] = defaultdict(lambda: defaultdict(list))
    emote_re = re.compile(r'<a?:([^:]+):[0-9]+>')

    for row in rows:
        msg_counts[row.author_id] += 1
        top_reactor_counts[row.author_id] = max(
            top_reactor_counts.get(row.author_id, 0), row.reactor_count
        )
        emotes = len(emote_re.findall(row.content))
        if emotes > 0:
            emote_counts[row.author_id] += emotes

        local_dt = row.timestamp.astimezone(TZ)
        by_author_day[row.author_id][local_dt.date()].append(local_dt)

    first_hours: list[float] = []
    last_hours: list[float] = []
    avg_hours: list[float] = []

    for days_map in by_author_day.values():
        dates = sorted(days_map.keys())
        silences: list[tuple[float, int, int]] = []
        for i in range(len(dates) - 1):
            d1 = dates[i]
            d2 = dates[i + 1]
            if d2 - d1 == timedelta(days=1):
                last_dt = max(days_map[d1])
                first_dt = min(days_map[d2])
                gap = (first_dt - last_dt).total_seconds()
                if 0 < gap < 86400:
                    silences.append((gap, last_dt.hour, first_dt.hour))

        if len(silences) >= 10:
            avg_hours.append(sum(s[0] for s in silences) / len(silences) / 3600)
            last_hours.append(sum(s[1] for s in silences) / len(silences))
            first_hours.append(sum(s[2] for s in silences) / len(silences))

    return (
        list(msg_counts.values()),
        [count for count in top_reactor_counts.values() if count > 0],
        list(emote_counts.values()),
        first_hours,
        last_hours,
        avg_hours,
    )


async def _collect_event_stats(
    db: gel.AsyncIOClient,
    start: datetime,
    end: datetime,
) -> tuple[list[int], list[int], list[int]]:
    raw_events = await _query(
        db,
        """
        SELECT calendar::GuildEvent {
            participants: { discord_id },
            projection: {
                medias: { duration }
            }
        }
        FILTER .start_time >= <datetime>$s AND .start_time < <datetime>$e
        """,
        s=start,
        e=end,
    )
    events = cast(list[_EventRow], raw_events)

    ev_counts: Counter[str] = Counter()
    proj_runtime: Counter[str] = Counter()
    bff_counts: dict[str, Counter[str]] = defaultdict(Counter)

    for ev in events:
        pids = [p.discord_id for p in ev.participants]
        runtime = sum((m.duration or 0) for m in ev.projection.medias) if ev.projection else 0
        for uid in pids:
            ev_counts[uid] += 1
            if ev.projection:
                proj_runtime[uid] += runtime
            for other in pids:
                if other != uid:
                    bff_counts[uid][other] += 1

    return (
        list(ev_counts.values()),
        [v for v in proj_runtime.values() if v > 0],
        [max(c.values()) for c in bff_counts.values() if c],
    )


async def _collect_wordle_stats(
    db: gel.AsyncIOClient,
    start: datetime,
    end: datetime,
) -> tuple[list[float], list[int]]:
    raw_msgs = await _query(
        db,
        """
        SELECT discord::Message { content }
        FILTER .timestamp >= <datetime>$s
          AND .timestamp < <datetime>$e
          AND .content ilike '**Your group is on a%'
        """,
        s=start,
        e=end,
    )
    wordle_msgs = cast(list[_WordleRow], raw_msgs)

    scores: dict[str, list[int]] = defaultdict(list)
    crowns: Counter[str] = Counter()
    mention_re = re.compile(r'<@(\d+)>')
    score_re = re.compile(r'(\d|X)/6:')

    for msg in wordle_msgs:
        for line in msg.content.split('\n'):
            for uid in mention_re.findall(line):
                if '👑' in line:
                    crowns[uid] += 1
                match = score_re.search(line)
                if match and match.group(1) != 'X':
                    scores[uid].append(int(match.group(1)))

    avg_scores = [sum(sc) / len(sc) for sc in scores.values() if sc]
    crown_vals = [v for v in crowns.values() if v > 0]
    return avg_scores, crown_vals


async def _collect_waicolle_stats(
    db: gel.AsyncIOClient,
    start: datetime,
    end: datetime,
) -> dict[str, list[float]]:
    raw_players = await _query(db, 'SELECT waicolle::Player { discord_id := .user.discord_id }')
    players = cast(list[_PlayerRow], raw_players)

    stats: dict[str, list[float]] = {
        'drop_totals': [],
        'drop_sa_rate': [],
        'roll_moecoins': [],
        'wasabi_totals': [],
        'wasabi_rate': [],
        'reroll_totals': [],
        'reroll_single_rate': [],
        'trade_totals': [],
        'cond_totals': [],
        'cond_rate': [],
        'free_totals': [],
    }

    for player in players:
        did = player.discord_id

        drops = await wrapped_get_drop_stats(db, discord_id=did, year_start=start, year_end=end)
        if drops.total_drops > 0:
            stats['drop_totals'].append(drops.total_drops)
            if drops.ranks:
                sa = sum(1 for r in drops.ranks if r.value in ('S', 'A')) / len(drops.ranks) * 100
                stats['drop_sa_rate'].append(sa)

        rolls = await wrapped_get_roll_stats(db, discord_id=did, year_start=start, year_end=end)
        if rolls.total_rolls > 0:
            stats['roll_moecoins'].append(rolls.total_moecoins)

        wasabi = await wrapped_get_wasabi_messages(
            db, discord_id=did, year_start=start, year_end=end
        )
        if wasabi.total_wasabi > 0:
            stats['wasabi_totals'].append(wasabi.total_wasabi)
            succ = sum(
                1
                for c in wasabi.contents
                if (m := WASABI_PATTERN.search(c)) and int(m.group(1)) > 0
            )
            stats['wasabi_rate'].append(succ / wasabi.total_wasabi * 100)

        rerolls = await wrapped_get_reroll_stats(
            db, discord_id=did, year_start=start, year_end=end
        )
        if rerolls.total_rerolls > 0:
            stats['reroll_totals'].append(rerolls.total_rerolls)
        if rerolls.single_rerolls > 0:
            stats['reroll_single_rate'].append(
                rerolls.single_success / rerolls.single_rerolls * 100
            )

        trades = await wrapped_get_trade_stats(db, discord_id=did, year_start=start, year_end=end)
        if trades.total_trades > 0:
            stats['trade_totals'].append(trades.total_trades)

        conds = await wrapped_get_conditional_stats(
            db, discord_id=did, year_start=start, year_end=end
        )
        if conds.total > 0:
            stats['cond_totals'].append(conds.total)
            succ = sum(
                1
                for c in conds.contents
                if (m := CONDITIONAL_PATTERN.search(c)) and int(m.group(1)) > 0
            )
            stats['cond_rate'].append(succ / conds.total * 100)

        free = await wrapped_get_free_stats(db, discord_id=did, year_start=start, year_end=end)
        free_total = free.event_count + free.coupon_count
        if free_total > 0:
            stats['free_totals'].append(free_total)

    return stats


async def compute_thresholds(year: int, end_month: int | None, client_username: str) -> None:
    start = datetime(year, 1, 1, tzinfo=TZ)
    if end_month is None or end_month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=TZ)
        range_label = f'{year}-01 to {year}-12'
    else:
        end = datetime(year, end_month + 1, 1, tzinfo=TZ)
        range_label = f'{year}-01 to {year}-{end_month:02d}'

    client = get_edgedb()
    try:
        client_row = await client_get_by_username(client, username=client_username)
        if client_row is None:
            raise ValueError(f'Client with username {client_username!r} not found')
        db = cast(gel.AsyncIOClient, client.with_globals(client_id=client_row.id))  # pyright: ignore[reportUnknownMemberType]

        print(f'Wrapped thresholds for {range_label} (client={client_username})')
        print('=' * 88)

        (
            msg_counts,
            top_reactors,
            emote_counts,
            first_h,
            last_h,
            avg_h,
        ) = await _collect_message_and_emote_stats(db, start, end)
        print('\n[messages.py]')
        print(_format_percentiles('message_count', msg_counts))
        print(_format_percentiles('top_message_reactors (>0)', top_reactors))
        print(_format_percentiles('night_avg_hours', avg_h, precision=2))
        print(_format_percentiles('night_last_msg_hour', last_h, precision=2))
        print(_format_percentiles('night_first_msg_hour', first_h, precision=2))

        print('\n[emotes.py]')
        print(_format_percentiles('emote_count (>0)', emote_counts))

        ev_counts, proj_runtime, bff_counts = await _collect_event_stats(db, start, end)
        print('\n[events.py]')
        print(_format_percentiles('total_events', ev_counts))
        print(_format_percentiles('proj_runtime_min (>0)', proj_runtime))
        print(_format_percentiles('top_bff_count', bff_counts))

        wordle_avg, wordle_crowns = await _collect_wordle_stats(db, start, end)
        print('\n[wordle.py]')
        print(_format_percentiles('wordle_avg_score', wordle_avg, precision=2))
        print(_format_percentiles('wordle_crowns (>0)', wordle_crowns))

        wc = await _collect_waicolle_stats(db, start, end)
        print('\n[waicolle.py]')
        print(_format_percentiles('drop_total', wc['drop_totals']))
        print(_format_percentiles('drop_sa_rate', wc['drop_sa_rate'], precision=1, suffix='%'))
        print(_format_percentiles('roll_moecoins', wc['roll_moecoins']))
        print(_format_percentiles('wasabi_total', wc['wasabi_totals']))
        print(_format_percentiles('wasabi_rate', wc['wasabi_rate'], precision=1, suffix='%'))
        print(_format_percentiles('reroll_total', wc['reroll_totals']))
        print(
            _format_percentiles(
                'reroll_single_rate', wc['reroll_single_rate'], precision=1, suffix='%'
            )
        )
        print(_format_percentiles('trade_total', wc['trade_totals']))
        print(_format_percentiles('conditional_total', wc['cond_totals']))
        print(_format_percentiles('conditional_rate', wc['cond_rate'], precision=1, suffix='%'))
        print(_format_percentiles('free_total', wc['free_totals']))
    finally:
        await client.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Compute wrapped percentile thresholds from EdgeDB data.'
    )
    parser.add_argument(
        '--year',
        type=int,
        default=datetime.now(TZ).year,
        help='Target year (default: current year).',
    )
    parser.add_argument(
        '--end-month',
        type=int,
        choices=range(1, 13),
        default=None,
        help='Last month to include (1-12, inclusive). Omit for the full year.',
    )
    parser.add_argument(
        '--client',
        default='nana',
        help='Client username to scope queries to (default: nana).',
    )
    args = parser.parse_args()
    asyncio.run(compute_thresholds(args.year, args.end_month, args.client))


if __name__ == '__main__':
    main()
