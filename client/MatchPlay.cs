// Copyright (c) 2026 Alan Wang
// Follow one running copy of Civ V. It enters the match from the main menu,
// moves on to a remake's new map and comes back after a lost connection.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace Civ5Match
{
    internal sealed class MatchPlay : IDisposable
    {
        private readonly MatchInvitation invitation;
        private readonly GameData data;
        private readonly string folder;
        private readonly int game;
        // Names this session, so that an answer from an earlier one counts for nothing.
        private readonly string mark = Guid.NewGuid().ToString("N").Substring(0, 8);

        private Task<Seat> opening;
        private Seat session;
        private Task<string> events;
        private volatile bool joined;
        private int beat, loads;
        private string load, pressed, message = "connecting", detail = "", atMenu;
        private bool left;  // The player has left the match and may click to return
        private DateTime menuAt = DateTime.MaxValue, retryAt;
        private readonly List<DateTime> lost = new List<DateTime>();
        internal bool Over { get; private set; }

        /// <summary>GAME is Civ V's process number and PROFILE its folder under My Games.</summary>
        internal MatchPlay(MatchInvitation invitation, int game, string profile)
        {
            this.invitation = invitation;
            this.game = game;
            folder = Path.Combine(profile, "Civ5 Match");
            Directory.CreateDirectory(folder);
            data = new GameData(profile);
        }

        /// <summary>Do what is due now. Call this about twice a second.</summary>
        internal void Step()
        {
            string press = data.Get("pressed"), seen = data.Get("seen") ?? "";
            bool clicked = press != null && press != pressed;
            pressed = press;
            if (menuAt == DateTime.MaxValue && seen.StartsWith(mark + "|", StringComparison.Ordinal)) menuAt = DateTime.UtcNow;

            if (events != null && events.IsCompleted) Settle();
            else if (session != null && !joined && load != null && data.Get("failed") == load)
            {
                End();
                Leave("failed");
            }
            else if (session != null && joined && AtMenu(seen))
            {
                End();
                Leave("left");
            }
            if (Over) return;
            if (clicked && left)
            {
                left = false;
                Say("connecting");
            }
            if (session == null && !left) Enter();

            ++beat;
            // While the match runs, the game shows nothing and only says where it is.
            if (session != null && joined || message == "eliminated") data.Show(beat, "close", mark + "-" + beat / 5, "", "", "", "");
            else if (session != null) data.Show(beat, "load", "", load, session.Save, "", "");
            else data.Show(beat, "show", menuAt == DateTime.MaxValue ? mark : "", "", "", message, detail);
        }

        private void Say(string code, string more = "")
        {
            if (code != message || more != detail) Console.WriteLine(more == "" ? code : code + ": " + more);
            message = code;
            detail = more;
        }

        private void Leave(string why)
        {
            left = true;
            Say(why);
        }

        // The same script answers from the main menu and from a running game. Two
        // separate answers from the menu mean that the player left the match.
        private bool AtMenu(string seen)
        {
            if (!seen.StartsWith(mark + "-", StringComparison.Ordinal)) return false;
            var parts = seen.Split('|');
            if (parts[1] != "menu") { atMenu = null; return false; }
            if (atMenu == null) atMenu = parts[0];
            return atMenu != parts[0];
        }

        private void Enter()
        {
            // Civ V's menu needs a moment after its first answer.
            if (DateTime.UtcNow < retryAt || menuAt == DateTime.MaxValue || DateTime.UtcNow < menuAt.AddSeconds(2)) return;
            if (opening == null)
            {
                File.Delete(Path.Combine(folder, "Match.Civ5Save"));
                opening = Task.Run(() => new Seat(folder, invitation));
                return;
            }
            if (!opening.IsCompleted) return;
            if (opening.IsFaulted)
            {
                var refusal = opening.Exception.InnerException as Seat.Refused;
                int code = refusal == null ? 1 : refusal.Code;
                opening = null;
                retryAt = DateTime.UtcNow.AddSeconds(code == GameLink.Eliminated ? 15 : 5);
                if (code == GameLink.Finished) Over = true;
                // Only a remake lets this player in again.
                else if (code == GameLink.Eliminated) Say("eliminated");
                else if (code == GameLink.Occupied) Say("occupied");
                else if (message != "remake") Say("unreachable", invitation.host);
                return;
            }
            session = opening.Result;
            opening = null;
            joined = false;
            // The game reads the seat when it loads the save, so bind it first.
            session.Bind(game);
            data.Name(session.Names);
            load = mark + "-" + ++loads;
            Say("loading");
            var link = session;
            events = Task.Factory.StartNew(() => Watch(link), TaskCreationOptions.LongRunning);
        }

        // Return how this session ended.
        private string Watch(Seat link)
        {
            Dictionary<string, object> line;
            while ((line = link.ReadEvent()) != null)
            {
                object over;
                if (line.ContainsKey("joined")) joined = true;
                // The connection waits for us after each of these.
                if (line.ContainsKey("finished") || line.ContainsKey("eliminated")) return line.ContainsKey("finished") ? "over" : "eliminated";
                if (line.ContainsKey("reload")) return "reload";
                if (line.TryGetValue("over", out over)) return (string)((Dictionary<string, object>)over)["reason"];
            }
            return link.ExitCode == 0 ? "left" : "lost";
        }

        private void Settle()
        {
            string end = events.IsFaulted ? "lost" : events.Result;
            End();
            var now = DateTime.UtcNow;
            if (end == "lost") lost.Add(now);
            lost.RemoveAll(at => at < now.AddMinutes(-10));
            if (end == "stuck" || lost.Count > 4)
            {
                // Four new tries within ten minutes, as the server counts them (RESCUES in coordinator.py).
                lost.Clear();
                Leave("stuck");
            }
            else if (end == "remake" || end == "eliminated") Say(end);
            else if (end == "left") Leave(end);
            else if (end == "reload" || end == "lost") Say("connecting");
            else Over = true;
            retryAt = now.AddSeconds(end == "eliminated" ? 15 : end == "reload" ? 0 : 3);
        }

        private void End()
        {
            if (session != null) session.Dispose();
            session = null;
            events = null;
            load = atMenu = null;
            joined = false;
        }

        public void Dispose()
        {
            if (opening != null)
                try { opening.Result.Dispose(); }
                catch (AggregateException) {}
            End();
            data.Set("state", "");
            data.Dispose();
        }
    }
}
