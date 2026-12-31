// Copyright (c) 2026 Alan Wang
// One player's seat for one loaded copy of the match. A second process of this
// program holds the connection, so a network problem can't disturb this one.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace Civ5Match
{
    internal sealed class Seat : IDisposable
    {
        // The match can't be joined now. CODE is one of GameLink's exit codes.
        internal sealed class Refused : IOException
        {
            internal readonly int Code;
            internal Refused(int code) : base("Could not join the match.") { Code = code; }
        }

        private sealed class Assignment
        {
            public int seat { get; set; }
            public int seats { get; set; }
            public int next { get; set; }
            public int port { get; set; }
            public int turnPort { get; set; }
            public int turn { get; set; }
            public uint seed { get; set; }
            public string room { get; set; }
            public int completed { get; set; }
            public bool held { get; set; }
            public string[] names { get; set; }
        }

        private readonly JavaScriptSerializer json = new JavaScriptSerializer();
        private readonly Process network;
        private readonly Assignment assignment;
        private MemoryMappedFile binding;
        internal string Save { get; private set; }
        internal string[] Names { get { return assignment.names; } }
        internal bool Finished { get; private set; }

        /// <summary>Take the seat and download the match as it is now into this folder.</summary>
        internal Seat(string folder, MatchInvitation invitation)
        {
            Save = Path.Combine(Path.GetFullPath(folder), "Match.Civ5Save");
            network = Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "--link") {
                WorkingDirectory = folder, UseShellExecute = false,
                RedirectStandardInput = true, RedirectStandardOutput = true
            });
            try
            {
                // Keep the ticket off command lines, and away from the game and its scripts.
                network.StandardInput.WriteLine(json.Serialize(invitation));
                string opening = network.StandardOutput.ReadLine();
                if (opening == null)
                {
                    network.WaitForExit();
                    throw new Refused(network.ExitCode);
                }
                assignment = json.Deserialize<Assignment>(opening);
                if (!Regex.IsMatch(assignment.room, @"\A[0-9a-f]{32}\z") || !File.Exists(Save))
                    throw new InvalidDataException("Invalid opening of the match.");
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        // The DLL looks for this when it loads the save. A save alone can't turn
        // an ordinary local game into a match. dll/BoundSeat.cpp reads the same layout.
        internal void Bind(int game)
        {
            binding = MemoryMappedFile.CreateNew(@"Local\Civ5Match.Seat." + game, 68);
            using (var view = binding.CreateViewAccessor())
            {
                view.Write(0, assignment.seat);
                view.Write(4, assignment.next);
                view.Write(8, assignment.port);
                view.Write(12, assignment.turnPort);
                view.Write(16, assignment.turn);
                view.Write(20, assignment.seed);
                view.WriteArray(24, Encoding.ASCII.GetBytes(assignment.room), 0, 32);
                view.Write(56, assignment.completed);
                view.Write(60, assignment.held ? 1 : 0);
                view.Write(64, assignment.seats);
            }
        }

        /// <summary>The next event of the connection, or null once it has ended.</summary>
        internal Dictionary<string, object> ReadEvent()
        {
            string line = network.StandardOutput.ReadLine();
            if (line == null) return null;
            var fields = json.Deserialize<Dictionary<string, object>>(line);
            if (fields.ContainsKey("joined")) Release();
            if (fields.ContainsKey("finished") || fields.ContainsKey("eliminated")) Finished = true;
            return fields;
        }

        internal int ExitCode { get { network.WaitForExit(); return network.ExitCode; } }

        // The game has read both. A save that is still open is deleted before the next one.
        private void Release()
        {
            if (binding != null) binding.Dispose();
            binding = null;
            try { File.Delete(Save); }
            catch (IOException) {}
            catch (UnauthorizedAccessException) {}
        }

        public void Dispose()
        {
            if (!network.HasExited)
            {
                // The end of its input tells the connection to close.
                network.StandardInput.Close();
                if (!network.WaitForExit(12000))
                {
                    network.Kill();
                    network.WaitForExit();
                }
            }
            network.Dispose();
            Release();
        }
    }
}
