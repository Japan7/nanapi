with ids_al := <array<int32>>$ids_al
select anilist::CharacterEdge {
  character: { id_al },
  character_role,
  media: {
    id_al, favourites, site_url, type, id_mal, title_user_preferred, title_native,
    title_english, synonyms, description, status, season, season_year, episodes, duration,
    chapters, cover_image_extra_large, cover_image_color, popularity, is_adult, genres,
  },
  voice_actors: {
    id_al, favourites, site_url, name_user_preferred, name_native, name_alternative,
    description, image_large, gender, age, date_of_birth_year, date_of_birth_month,
    date_of_birth_day, date_of_death_year, date_of_death_month, date_of_death_day,
  } order by .favourites desc,
}
filter .character.id_al in array_unpack(ids_al)
order by .media.popularity desc
