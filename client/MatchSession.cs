// Copyright (c) 2026 Alan Wang
// The messages from the match server. docs/protocol.md describes them.
using System.Collections.Generic;

namespace Civ5Match
{
    internal static class MatchSession
    {
        internal static bool CorrectionOwner(int seat, int owner, bool opponent)
        {
            // BNW reserves the last player slot for barbarians.
            return opponent ? owner >= 0 && owner <= 63 && owner != seat : owner == seat;
        }

        internal sealed class Result
        {
            public int team { get; set; }
            public int victory { get; set; }
        }

        // Any line from the server. Most carry only a few of these.
        internal sealed class Order
        {
            public Result result { get; set; }
            public int[] eliminated { get; set; }
            public int[] waiting { get; set; }  // Seats whose click from this window is still to be judged
            public string room { get; set; }
            public int sequence { get; set; }
            public int turn { get; set; }
            public string command { get; set; }
            public long? applyAt { get; set; }
            public uint? before { get; set; }
            public int[][] targets { get; set; }
            public bool advance { get; set; }
            public bool held { get; set; }
            public bool stale { get; set; }
            public bool rejected { get; set; }
            public bool ending { get; set; }  // This refusal answers End Turn
            public int[] roster { get; set; }
            public double? clock { get; set; }
            public double sent { get; set; }
            public int sample { get; set; }
            public string chat { get; set; }
            public int sender { get; set; }
            public int to { get; set; }  // A player, or -1 for everyone
            public long[] timer { get; set; }
            public Dictionary<string, object> over { get; set; }
            public bool reload { get; set; }
        }

        internal sealed class Snapshot
        {
            public int turn { get; set; }
            public bool net { get; set; }
            public string build { get; set; }
        }

        internal sealed class View
        {
            public int seat { get; set; }
            public Snapshot player { get; set; }
        }

        internal sealed class Welcome
        {
            public string room { get; set; }
            public string build { get; set; }
            public int sequence { get; set; }
            public int turn { get; set; }
            public Order[] orders { get; set; }
            public bool held { get; set; }
            public bool barrier { get; set; }
            public bool incompatible { get; set; }
            public bool reload { get; set; }
        }

        // How a player's reported state differs from the server's: one correction at most.
        internal sealed class Comparison
        {
            public string room { get; set; }
            public int sequence { get; set; }
            public bool matched { get; set; }
            public bool unhandled { get; set; }
            public int remaining { get; set; }
            public int[] city { get; set; }
            public int[] food { get; set; }
            public int[] cityHp { get; set; }
            public int[] research { get; set; }
            public int[] culture { get; set; }
            public int[] faith { get; set; }
            public int[] experience { get; set; }
            public int[] moves { get; set; }
            public int[] hp { get; set; }
            public int[] opponent { get; set; }
            public int[] treasury { get; set; }
            public uint[] random { get; set; }
        }
    }
}
