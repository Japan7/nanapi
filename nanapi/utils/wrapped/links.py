lazy import re
lazy from collections import Counter
lazy from typing import cast

lazy from gel import AsyncIOClient

lazy from nanapi.database.wrapped.wrapped_get_link_stats import (
    WrappedGetLinkStatsResult,
    wrapped_get_link_stats,
)
lazy from nanapi.models.wrapped import WrappedEmbed
lazy from nanapi.utils.wrapped.common import (
    COLOR_TWITTER,
    get_medal,
    get_wrapped_footer,
    get_year_bounds,
)

# ============================================================================
# Constants
# ============================================================================

# Platform info: (field_name, emoji, display_name, sarcastic_comment)
PLATFORMS = [
    ('twitter_count', '🐦', 'Twitter/X', ':nicolas: certified'),
    ('youtube_count', '📺', 'YouTube', 'YouTube addict detected. Your recs must be wild. 📺'),
    ('tenor_count', '🎭', 'Tenor GIFs', 'GIF spammer extraordinaire. Words are overrated. 🎭'),
    ('reddit_count', '🟠', 'Reddit', 'Redditor moment :jeanjean:. Upvotes to the left. 🟠'),
    ('bluesky_count', '🦋', 'Bluesky', 'Early Bluesky adopter. Very avant-garde. 🦋'),
    ('discord_count', '💬', 'Discord', 'Sharing Discord links on Discord. Meta. 💬'),
    ('github_count', '🐙', 'GitHub', 'Open source enthusiast or just flexing your commits? 🐙'),
    ('anilist_count', '📊', 'AniList', 'Weeb credentials verified. Your taste is... unique. 📊'),
    ('instagram_count', '📷', 'Instagram', 'Instagram in a Discord server? Bold move. 📷'),
    ('wikipedia_count', '📚', 'Wikipedia', 'The intellectual. Actually reads sources. 📚'),
    ('steam_count', '🎮', 'Steam', 'Gamer alert. Your backlog must be massive. 🎮'),
]


TWITTER_STATUS_URL = re.compile(
    r'https?://(?:www\.)?(?:x\.com|twitter\.com|vxtwitter\.com|fixupx\.com|'
    r'fxtwitter\.com|fixvx\.com|girlcockx\.com)/([a-zA-Z0-9_]{1,15})/status(?:es)?/(\d+)',
    re.IGNORECASE,
)
HASHTAG = re.compile(r'(?<![\w#])#([^\W_][\w]*)', re.UNICODE)


# ============================================================================
# Embed Builders
# ============================================================================


def build_link_stats_embed(
    stats: WrappedGetLinkStatsResult,
    year: int,
) -> WrappedEmbed | None:
    """Build embed showing link sharing statistics."""
    if stats.total_link_count == 0:
        return None

    # Collect platforms with non-zero counts
    platform_stats: list[tuple[str, str, int, str]] = []
    for field_name, emoji, display_name, platform_comment in PLATFORMS:
        count = getattr(stats, field_name)
        if count > 0:
            platform_stats.append((emoji, display_name, count, platform_comment))

    # Sort by count descending
    platform_stats.sort(key=lambda x: x[2], reverse=True)

    # Build description
    lines: list[str] = [f'You shared **{stats.total_link_count:,}** links this year.']

    if platform_stats:
        lines.append('\n**Your link diet:**')
        # Show top 5 platforms
        for emoji, name, count, _ in platform_stats[:5]:
            pct = count / stats.total_link_count * 100
            lines.append(f'{emoji} **{name}**: {count:,} ({pct:.1f}%)')

    # Add sarcastic comment based on top platform
    if platform_stats:
        top_count = platform_stats[0][2]
        top_comment = platform_stats[0][3]
        top_pct = top_count / stats.total_link_count * 100

        if top_pct > 50:
            comment = top_comment
        else:
            comment = 'A diverse link portfolio. You have range. 📈'

        lines.append(f'\n_{comment}_')

    return WrappedEmbed(
        title=f'🔗 Links Shared in {year}',
        description='\n'.join(lines),
        color=COLOR_TWITTER,
        footer=get_wrapped_footer(year),
    )


def build_twitter_stats_embeds(stats: WrappedGetLinkStatsResult, year: int) -> list[WrappedEmbed]:
    """Rank shared tweet authors and hashtags found in their embedded text."""
    users: Counter[str] = Counter()
    hashtags: Counter[str] = Counter()

    for message in stats.twitter_messages:
        tweets = list(TWITTER_STATUS_URL.finditer(message.content))
        users.update(match.group(1).lower() for match in tweets)
        tweet_ids = {match.group(2) for match in tweets}
        seen_embeds: set[str] = set()
        for embed in message.embeds or []:
            if not isinstance(embed, dict):
                continue
            embed_data = cast(dict[str, object], embed)
            url = embed_data.get('url')
            description = embed_data.get('description')
            if not isinstance(url, str) or not isinstance(description, str):
                continue
            match = TWITTER_STATUS_URL.match(url)
            if not match or match.group(2) not in tweet_ids or match.group(2) in seen_embeds:
                continue
            seen_embeds.add(match.group(2))
            hashtags.update(tag.casefold() for tag in HASHTAG.findall(description))

    embeds: list[WrappedEmbed] = []
    for title, intro, prefix, counts in (
        ('🐦 Top Twitter users', 'These are the accounts you shared most this year.', '@', users),
        (
            '#️⃣ Top Twitter hashtags',
            'These hashtags appeared most often in the tweets you shared this year.',
            '#',
            hashtags,
        ),
    ):
        top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:5]
        if top:
            embeds.append(
                WrappedEmbed(
                    title=f'{title} in {year}',
                    description=intro
                    + '\n\n'
                    + '\n'.join(
                        f'{get_medal(i)} '
                        + (
                            f'[**@{name}**](https://x.com/{name})'
                            if prefix == '@'
                            else f'**#{name}**'
                        )
                        + f' × **{count:,}**'
                        for i, (name, count) in enumerate(top)
                    ),
                    color=COLOR_TWITTER,
                    footer=get_wrapped_footer(year),
                )
            )
    return embeds


# ============================================================================
# Public API
# ============================================================================


async def get_link_stats_embeds(
    edgedb: AsyncIOClient,
    discord_id: str,
    year: int,
) -> list[WrappedEmbed]:
    """Fetch link statistics and build embeds for a user's wrapped."""
    year_start, year_end = get_year_bounds(year)

    stats = await wrapped_get_link_stats(
        edgedb,
        discord_id=discord_id,
        year_start=year_start,
        year_end=year_end,
    )

    embeds: list[WrappedEmbed] = []

    embed = build_link_stats_embed(stats, year)
    if embed:
        embeds.append(embed)

    embeds.extend(build_twitter_stats_embeds(stats, year))
    return embeds
