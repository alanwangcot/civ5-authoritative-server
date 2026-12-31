// Copyright (c) 2026 Alan Wang
// Civ5Match.exe INVITATION: join a match with this PC's own copy of Civ V.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;

[assembly: AssemblyTitle("Civ V match client")]
[assembly: AssemblyCopyright("Copyright (c) 2026 Alan Wang")]

namespace Civ5Match
{
    internal static class Program
    {
        private const string Usage =
            "Civ5Match.exe INVITATION.civ5join [--game PROCESS] [--profile FOLDER]\n\n" +
            "Starts Civ V through Steam, unless it is already open, and keeps it in the match\n" +
            "until you close the game. Install the match files first, see docs/playing.md.\n\n" +
            "  --game     the number of the Civ V process to use\n" +
            "  --profile  Civ V's folder under My Games, if it is not in your Documents\n";

        private static int Main(string[] args)
        {
            if (args.Length == 1 && args[0] == "--link") return GameLink.Run();
            string file = null, profile = null;
            int chosen = 0;
            try
            {
                for (int i = 0; i < args.Length; ++i)
                    if (args[i] == "--game") chosen = Int32.Parse(args[++i]);
                    else if (args[i] == "--profile") profile = args[++i];
                    else if (file == null && !args[i].StartsWith("-", StringComparison.Ordinal)) file = args[i];
                    else throw new ArgumentException();
                if (file == null) throw new ArgumentException();
            }
            catch (Exception)
            {
                Console.Error.Write(Usage);
                return 2;
            }
            if (profile == null) profile = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "My Games", "Sid Meier's Civilization 5");
            // One program for each player. A second would fight over the same seat and file.
            bool first;
            using (new Mutex(true, @"Local\Civ5Match." + (chosen == 0 ? "" : chosen.ToString()), out first))
            {
                if (!first) return Fail("Civ5Match is already running. Close its window first.");
                try { return Play(MatchInvitation.Read(File.ReadAllText(file)), chosen, profile); }
                catch (InvalidDataException e) { return Fail(e.Message); }
                catch (IOException e) { return Fail(e.Message); }
                catch (UnauthorizedAccessException e) { return Fail(e.Message); }
            }
        }

        private static int Fail(string message)
        {
            Console.Error.WriteLine(message);
            return 1;
        }

        private static int Play(MatchInvitation invitation, int chosen, string profile)
        {
            using (Process game = chosen == 0 ? Find() ?? Start() : Process.GetProcessById(chosen))
            {
                string installed = InstalledBuild(game);
                if (installed != null && installed != invitation.build)
                    return Fail("This match needs the match files " + invitation.build + ". Your game has " +
                                (installed == "" ? "none. See docs/playing.md." : installed + "."));
                using (var play = new MatchPlay(invitation, game.Id, profile))
                {
                    while (!play.Over && !game.WaitForExit(400)) play.Step();
                    Console.WriteLine(play.Over ? "The match has ended." : "Civ V has closed. Open the invitation again to return to the match.");
                }
            }
            return 0;
        }

        private static Process Find()
        {
            return Process.GetProcesses().FirstOrDefault(
                p => p.ProcessName.StartsWith("CivilizationV", StringComparison.OrdinalIgnoreCase));
        }

        private static Process Start()
        {
            Console.WriteLine("Starting Civ V through Steam. If it does not open, start it yourself.");
            Process.Start(new ProcessStartInfo("steam://rungameid/8930") { UseShellExecute = true });
            Process game;
            while ((game = Find()) == null) Thread.Sleep(500);
            return game;
        }

        // The build of the match files beside this game, "" without them, or null if it can't be read.
        private static string InstalledBuild(Process game)
        {
            string root;
            try { root = Path.GetDirectoryName(game.MainModule.FileName); }
            catch (System.ComponentModel.Win32Exception) { return null; }
            catch (InvalidOperationException) { return null; }
            // A test uses another program in Civ V's place.
            if (!Directory.Exists(Path.Combine(root, "Assets", "DLC"))) return null;
            string file = Path.Combine(root, "Assets", "DLC", "ServerMatch", "build-id.txt");
            return File.Exists(file) ? File.ReadAllText(file).Trim() : "";
        }
    }
}
