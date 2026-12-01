with ids_al := <array<int32>>$ids_al
select waicolle::Player {
  *,
  user: { discord_id },
  characters := (select .tracked_characters { id_al } filter .id_al in array_unpack(ids_al)),
}
filter .client = global client
  and any(.tracked_characters.id_al in array_unpack(ids_al))
