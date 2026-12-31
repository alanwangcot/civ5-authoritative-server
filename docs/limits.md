# Known limits

## Not tested enough

- **Two real PCs.** The tests play complete matches between games without graphics, with all their network parts. The larger mod that this comes from is played by people over the internet. Nobody has yet confirmed a match with exactly these files on two real PCs.
- **The installer and the match screen in Civ V itself.** They were rewritten for this repository and have been checked by scripts only. The other changed screens are the ones the larger mod uses.
- **Building on Windows.** The three build scripts have only been run with Wine on Linux, where the host's build needed small changes for Wine. The steps in [Building](building.md) have not been tried on Windows itself.
- **Long matches of the plain game.** The automatic matches here end after forty turns. Late rules, such as the World Congress, espionage or spaceships, were tested in the larger mod.
- Three to eight players have been tested less than two.

## Not possible

- More than eight players.
- **Computer opponents.** Only people and city-states can play. Civ V's AI takes over a person's seat while they are away, but it makes no deals with people.
- Teams. Players can ally by treaty.
- Mods, scenarios, and any other DLL.
- Hot seat, Pitboss and Play by e-mail.
- Joining a match that is already running as a new player. All seats are given at the start.
- Saving a match as a player, or going on with it in the normal game.
- macOS and Linux for players. Civ V has another DLL there.

## Different from the normal game

- A trade is one offer with everything in it, and each resource and treaty can be in it only once. Peace, friendship, research and defensive pacts are always signed by both sides together.
- With Shift you can only add moves and road building to a unit's orders.
- One player's order must finish before their next. On a slow connection, very fast clicks are refused with a message.
- When time runs out, open choices such as a policy or a new technology wait for the next turn.

## Cheating

The server checks every order, so nobody can do anything that the rules forbid, or act for another player. But each PC still has the complete game in its memory, as in Civ V's own multiplayer. **A changed DLL could show hidden parts of the map.** Play with people you trust.

## Security

- An invitation works like a password. Send it privately.
- The connection is encrypted, and the client accepts only the match's own certificate.
- The server reads only its own short text messages from players, never files or program code. Even so, run it as a user without other rights.
