with
  messages := (
    select discord::Message
    filter
      .author_id = <str>$discord_id
      and .timestamp >= <datetime>$year_start
      and .timestamp < <datetime>$year_end
  ),
  # Extract all custom emotes from message content
  # Discord custom emotes format: <:name:id> or <a:name:id> (animated)
  emote_matches := (
    for msg in messages
    union (
      for m in re_match_all('<a?:([^:]+):[0-9]+>', msg.content)
      union m
    )
  ),
  # Group emotes by name and count occurrences
  emote_groups := (
    group emote_matches
    using name := emote_matches[0]
    by name
  ),
  # Reactions the user added to other users' messages
  reactions := (
    select discord::Reaction
    filter
      .user_id = <str>$discord_id
      and .message.timestamp >= <datetime>$year_start
      and .message.timestamp < <datetime>$year_end
  ),
  reaction_groups := (
    group reactions
    using emoji_key := reactions.emoji_key
    by emoji_key
  ),
  # Group reactions by the author of the reacted message
  target_groups := (
    group reactions
    using author_id := reactions.message.author_id
    by author_id
  )
select {
  total_emote_count := count(emote_matches),
  # Return emote counts grouped by name (sorted by count in Python)
  emote_counts := (
    select emote_groups {
      name := .key.name,
      count := count(.elements)
    }
  ),
  # Return reaction counts grouped by emoji (sorted by count in Python)
  reaction_counts := (
    select reaction_groups {
      name := .key.emoji_key,
      count := count(.elements)
    }
  ),
  # Top 5 authors whose messages the user reacted to the most
  top_reacted_authors := (
    select target_groups {
      discord_id := .key.author_id,
      count := count(.elements)
    }
    order by count(.elements) desc
    limit 5
  ),
}
