# Rules for anyone changing this repo (people, Claude, Cursor, any other agent)

- Run `python3 -m pytest -q tests` before every push. All tests pass, and none is deleted or loosened to make a change fit. If a test blocks a change, ask the owner first.
- Everything on the page that came from somewhere else (headline, post, video, drop, date, restock, price) keeps a link to its source. Adding a summary never replaces the link.
- Nothing looks tappable and then does nothing. The two header buttons go to the Gouge Check and the restocks list.
- When restyling or rewriting a section, list what it does today (links, buttons, filters) and check that each one still works afterwards. If something has to go, say so in the first line of the pull request.
- `docs/index.html` also has a copy published as a Claude artifact. The artifact's daily refresh updates its data files only, so a page change made here has to be made there too. Two parts live only here, because the artifact can't reach the suggestion box: the `#poki-form` box and the `#poki-gift` card that opens from a `#poki-send=` link.
- Creature thumbnails (`docs/creatures/*-tile.jpg`) are cut around the creature, never at a fixed spot. Each creature in `docs/data/creatures.json` has a `box`: left, top, right and bottom of the creature in percent of its picture. New or swapped picture: measure a new box and remake the thumbnail with the rule in `tests/test_artwork.py`.
