using System;
using System.IO;

// Stand-in for pg_dump.exe and pg_restore.exe in the F7FIVE0 backup tests. It decides what it is from its own file
// name. Built by Get-FakePgExe in backup.helpers.ps1 with the .NET Framework csc.exe. Behaviour comes from the
// environment of the process that runs it:
//   F7FAKE_LOG  file to append one line per call to (program, arguments, PGPASSWORD)
//   F7FAKE_MODE ok (default) | dumpfail (writes a partial file, exits 1) | thin (pg_restore -l prints 5 lines)
public static class FakePg {
    public static int Main(string[] args) {
        string self = Path.GetFileNameWithoutExtension(System.Reflection.Assembly.GetExecutingAssembly().Location).ToLowerInvariant();
        string log = Environment.GetEnvironmentVariable("F7FAKE_LOG");
        string mode = Environment.GetEnvironmentVariable("F7FAKE_MODE");
        if (mode == null || mode.Length == 0) mode = "ok";
        if (log != null && log.Length > 0) {
            string pw = Environment.GetEnvironmentVariable("PGPASSWORD");
            File.AppendAllText(log, self + " ARGS " + string.Join("|", args) + " PGPASSWORD=" + (pw == null ? "<unset>" : pw) + Environment.NewLine);
        }
        if (self == "pg_dump") {
            string file = null;
            foreach (string a in args) { if (a.StartsWith("--file=")) file = a.Substring(7); }
            if (file == null) return 3;
            File.WriteAllText(file, "PGDMP fake dump body " + new string('x', 2000));
            if (mode == "dumpfail") { Console.Error.WriteLine("pg_dump: error: connection to server failed"); return 1; }
            return 0;
        }
        if (self == "pg_restore") {
            int n = (mode == "thin") ? 5 : 120;
            for (int i = 0; i < n; i++) Console.WriteLine("; toc entry " + i);
            return 0;
        }
        return 2;
    }
}
