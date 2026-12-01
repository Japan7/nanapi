with ids_al := <array<int32>>$ids_al
select waicolle::Waifu {
  *,
  character: { id_al },
  owner: { user: { discord_id } },
  original_owner: { user: { discord_id } },
  custom_position_waifu: { id },
}
filter .client = global client
  and .character.id_al in array_unpack(ids_al)
  and not .disabled
order by .timestamp desc
