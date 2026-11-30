# skully

Hooded-skull puppet pack. `source.png` is cut into parts (body, head, armL, armR, chain) by `make.swift`;
the Mac app animates them with Core Animation (`puppet` packs, see `setPuppetState` in `mac/app/main.swift`).

Install / update the live copy:

```bash
cp -R packs/skully/ ~/.config/jester/bots/skully/ && jester bot skully
# after editing part polygons:  cd ~/.config/jester/bots/skully && swift make.swift
# after editing sound recipes:  cd ~/.config/jester/bots/skully && swift sounds.swift
```

Not bundled into Jester.app (build.sh copies only jester and pixel).

## Extras (done)
- [ ] ~~Looks at your cursor~~: removed, not worth the CPU.
- [x] Reacts when dragged: leans against the pull, wobbles when let go.
- [x] Click reaction: quick squish or spin before jumping to the session.
- [x] Idle tricks: every 30-60 s a random stretch, yawn-slump or look-around.
- [x] Sounds: own spooky set in `sounds/` (made by `sounds.swift`), mapped per event under `"sounds"` in `bot.json`:
  done=toll, waiting=rattle, error=thud, click=clack, drag release=jingle, idle trick=ooo. Speech babble unchanged.
- [x] Ground shadow that shrinks while he jumps.
- [x] Blue wisp orb + glowing eyes (`"orb"`, `"eyes"` in `bot.json`), react to state; bats fly out of the hood on done (`"bats"`).
- [x] Voice: macOS Sandy (`"voice"`), his own spoken lines (`"lines"`, `{p}` = project name).

`make.swift` only rewrites the `"puppet"` layout in `bot.json`; every other key is kept.

## Revert to the single-image reaper (pre-parts)
```bash
B=~/.config/jester/backups/reaper-v1-20261126-162650
rm -rf ~/.config/jester/bots/reaper && cp -R $B/pack ~/.config/jester/bots/reaper
rm -rf ~/.local/share/jester/Jester.app && cp -R $B/Jester.app ~/.local/share/jester/
launchctl kickstart -k gui/$(id -u)/io.github.tupesanket1999.jester
```
Later versions: `git log --follow packs/skully mac/app/main.swift`, check out a commit, run `mac/install.sh`.
