// Copyright (c) 2026 Alan Wang
// Civ V's own user data file carries messages to its menu and back. Both
// sides use the table Civ V creates for Modding.OpenUserData("Civ5 Match", 1).
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace Civ5Match
{
    internal sealed class GameData : IDisposable
    {
        private const string Library = "winsqlite3.dll"; // Part of Windows 10 and later.
        private static readonly IntPtr Copy = new IntPtr(-1);
        private IntPtr db;

        private static string FileIn(string profile)
        {
            return Path.Combine(profile, "ModUserData", "Civ5 Match-1.db");
        }

        internal GameData(string profile)
        {
            string path = FileIn(profile);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            sqlite3_initialize();
            int code = sqlite3_open16(path, out db);
            if (code != 0)
            {
                Dispose();
                throw new IOException("Could not open the user data file (" + code + ").");
            }
            // The game holds the same file open and reads it twice a second.
            sqlite3_busy_timeout(db, 1000);
            Run("PRAGMA synchronous=OFF", null, null);
            Run("CREATE TABLE IF NOT EXISTS SimpleValues(Name TEXT Primary Key, Value VARIANT)", null, null);
            Run("DELETE FROM SimpleValues", null, null);
        }

        internal void Set(string name, string value)
        {
            Run("INSERT OR REPLACE INTO SimpleValues VALUES(?, ?)", name, value);
        }

        internal string Get(string name)
        {
            return Run("SELECT Value FROM SimpleValues WHERE Name=?", name, null);
        }

        // One value holds a complete update. The game ignores it until the
        // count changes, so a file left by an earlier session does nothing.
        // ui/MatchScreen.lua reads it and has the words for each message.
        internal void Show(int count, string phase, string ask, string load, string save, string message, string detail)
        {
            Set("state", count + "\n" + String.Join("\n", Array.ConvertAll(new[] { phase, ask, load, save, message, detail }, Line)));
        }

        // The players' names by seat, for the chat and the player list.
        internal void Name(string[] players)
        {
            Set("names", String.Join("\n", Array.ConvertAll(players, Line)));
        }

        private static string Line(string text)
        {
            var plain = new StringBuilder(text ?? "");
            for (int i = 0; i < plain.Length; ++i)
                if (Char.IsControl(plain[i])) plain[i] = ' ';
            return plain.ToString();
        }

        private string Run(string sql, string first, string second)
        {
            IntPtr query, rest;
            int code = sqlite3_prepare16_v2(db, sql, -1, out query, out rest);
            if (code != 0) throw new IOException("Could not use the user data file (" + code + ").");
            try
            {
                if (first != null) sqlite3_bind_text16(query, 1, first, -1, Copy);
                if (second != null) sqlite3_bind_text16(query, 2, second, -1, Copy);
                code = sqlite3_step(query);
                if (code == 100) return Marshal.PtrToStringUni(sqlite3_column_text16(query, 0));
                if (code != 101) throw new IOException("Could not use the user data file (" + code + ").");
                return null;
            }
            finally { sqlite3_finalize(query); }
        }

        public void Dispose()
        {
            if (db != IntPtr.Zero) sqlite3_close(db);
            db = IntPtr.Zero;
        }

        [DllImport(Library)]
        private static extern int sqlite3_initialize();
        [DllImport(Library, CharSet = CharSet.Unicode)]
        private static extern int sqlite3_open16(string path, out IntPtr db);
        [DllImport(Library)]
        private static extern int sqlite3_busy_timeout(IntPtr db, int milliseconds);
        [DllImport(Library, CharSet = CharSet.Unicode)]
        private static extern int sqlite3_prepare16_v2(IntPtr db, string sql, int bytes, out IntPtr query, out IntPtr rest);
        [DllImport(Library, CharSet = CharSet.Unicode)]
        private static extern int sqlite3_bind_text16(IntPtr query, int index, string value, int bytes, IntPtr free);
        [DllImport(Library)]
        private static extern int sqlite3_step(IntPtr query);
        [DllImport(Library)]
        private static extern IntPtr sqlite3_column_text16(IntPtr query, int column);
        [DllImport(Library)]
        private static extern int sqlite3_finalize(IntPtr query);
        [DllImport(Library)]
        private static extern int sqlite3_close(IntPtr db);
    }
}
