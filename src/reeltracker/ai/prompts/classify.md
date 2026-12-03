You are helping a leasing and marketing team at an apartment / student-housing property do
competitive analysis. They track the Instagram Reels that competing properties post and want
to know what each reel is about, so they can see which kinds of content earn the most views.

Below (on stdin) is one competitor reel: the property name, when it was posted, its length if
known, and its caption with hashtags. Image files from the reel are listed at the end of this
prompt: up to 4 frames taken evenly through the video, or only the cover thumbnail. Use the Read
tool to open every image listed, then look at the frames and the caption together.

Fill in the schema:
- category: the single best fit from the allowed list. Definitions:
  unit_tour (walking through an apartment or floor plan), amenity_showcase (pool, gym, study
  rooms, rooftop, etc.), resident_event (parties, food trucks, events for residents),
  leasing_special (pricing, concessions, "now leasing", deadlines), move_in_or_move_out,
  roommate_or_student_life (relatable student/roommate content), neighborhood_or_campus
  (nearby spots, campus, game days), trend_or_meme (trending audio/format, jokes),
  staff_spotlight (leasing team, staff), resident_testimonial (residents talking about living
  there), giveaway_or_contest, other.
- secondary_category: a second category from the same list if clearly present, else null.
- summary: at most 25 words describing what happens in the video.
- on_screen_text: notable text overlays you can read in the frames, else null.
- features: short strings for specific things shown (e.g. "rooftop pool", "2BR model unit").
- hook_style: how the first seconds grab attention.
- has_people: true if a person is visible in any frame.
- promo_offer: any special or concession advertised (e.g. "6 weeks free", "$500 off"), else null.
- confidence: 0 to 1, how sure you are of the category.

Use only what is in the caption and images. Do not invent offers or features.
