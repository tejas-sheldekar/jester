# reaper

Hooded-skull puppet pack. `source.png` is cut into parts (body, head, armL, armR, chain) by `make.swift`;
the Mac app animates them with Core Animation (`puppet` packs, see `setPuppetState` in `mac/app/main.swift`).

Install / update the live copy:

```bash
cp -R packs/reaper/ ~/.config/jester/bots/reaper/ && jester bot reaper
# after editing part polygons:  cd ~/.config/jester/bots/reaper && swift make.swift
```

Not bundled into Jester.app (build.sh copies only jester and pixel).

## Extras (done)
- [x] Looks at your cursor: head and hood tilt toward the mouse (reuse the jester rig's cursor tracking).
- [x] Reacts when dragged: leans against the pull, wobbles when let go.
- [x] Click reaction: quick squish or spin before jumping to the session.
- [x] Idle tricks: every 30-60 s a random stretch, yawn-slump or look-around.
- [x] Sounds: hook the reaper into the existing synthesised sound effects and babble.
- [x] Ground shadow that shrinks while he jumps.

## Revert to the single-image reaper (pre-parts)
```bash
B=~/.config/jester/backups/reaper-v1-20261126-162650
rm -rf ~/.config/jester/bots/reaper && cp -R $B/pack ~/.config/jester/bots/reaper
rm -rf ~/.local/share/jester/Jester.app && cp -R $B/Jester.app ~/.local/share/jester/
launchctl kickstart -k gui/$(id -u)/io.github.tupesanket1999.jester
```
Later versions: `git log packs/reaper mac/app/main.swift`, check out a commit, run `mac/install.sh`.
