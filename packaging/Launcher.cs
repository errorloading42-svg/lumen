// Lumen.exe: the single file people download.
//
// The app itself is carried inside as a zip. It is unpacked once for each build into
// %LOCALAPPDATA%\Lumen\app and started from there, so only the first launch of a
// version has to wait. Unpacking a temporary copy on every launch took several seconds.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Lumen")]
[assembly: AssemblyProduct("Lumen")]
[assembly: AssemblyDescription("A Spotify front end for Windows")]

internal static class Launcher
{
    private const string ApplyUpdate = "--apply-update";  // <installed exe> <old pid> relaunch|quiet

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string self = Assembly.GetExecutingAssembly().Location;
            if (args.Length >= 3 && args[0] == ApplyUpdate) WaitFor(args[2]);  // its files are in use
            // Say what the wait is for, except when tidying up after Lumen has been closed.
            bool quiet = args.Length >= 4 && args[0] == ApplyUpdate && args[3] == "quiet";
            string app = Unpack(quiet ? null : args.Length > 0 && args[0] == ApplyUpdate
                                ? "Updating Lumen" : "Setting up Lumen");

            // How the app knows which file to update and to start with Windows.
            File.WriteAllText(Path.Combine(app, "launcher.txt"), self, Encoding.UTF8);
            var start = new ProcessStartInfo(Path.Combine(app, "Lumen.exe"), Quote(args));
            start.UseShellExecute = false;
            start.WorkingDirectory = app;
            start.EnvironmentVariables["LUMEN_LAUNCHER"] = self;
            Process.Start(start);
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show("Lumen could not start.\n\n" + error.Message, "Lumen",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static void WaitFor(string pid)
    {
        try { Process.GetProcessById(int.Parse(pid)).WaitForExit(90000); }
        catch (ArgumentException) { }  // already gone
        catch (FormatException) { }
    }

    private static string Resource(string name)
    {
        using (var reader = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream(name)))
            return reader.ReadToEnd().Trim();
    }

    private static string Unpack(string message)
    {
        string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if (string.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string root = Path.Combine(local, "Lumen");
        string app = Path.Combine(root, "app"), fresh = app + ".new", old = app + ".old";
        string marker = Path.Combine(app, "build.txt"), build = Resource("build");
        Func<bool> ready = () => File.Exists(marker) && File.ReadAllText(marker).Trim() == build
                                 && File.Exists(Path.Combine(app, "Lumen.exe"));
        if (ready()) return app;

        using (var turn = new Mutex(false, "Local\\LumenUnpack"))
        {
            try { turn.WaitOne(120000); }
            catch (AbandonedMutexException) { }
            try
            {
                if (ready()) return app;  // another copy did it while we waited
                Remove(fresh);
                Remove(old);
                Directory.CreateDirectory(root);
                using (var payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
                using (var zip = new ZipArchive(payload, ZipArchiveMode.Read))
                    Extract(zip, fresh, message);
                File.WriteAllText(Path.Combine(fresh, "build.txt"), build);
                if (Directory.Exists(app) && !Move(app, old))
                {
                    // An older Lumen is open: leave it be. Starting it brings its window forward.
                    Remove(fresh);
                    return app;
                }
                Directory.Move(fresh, app);
                Remove(old);
                return app;
            }
            finally { turn.ReleaseMutex(); }
        }
    }

    private static void Extract(ZipArchive zip, string folder, string message)
    {
        using (var progress = message == null ? null : new Progress(message))
        {
            if (progress != null) progress.Show();
            int done = 0;
            foreach (var entry in zip.Entries)
            {
                if (entry.Name.Length > 0)
                {
                    string path = Path.Combine(folder, entry.FullName);
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    entry.ExtractToFile(path, true);
                }
                if (progress != null) progress.Reached(++done, zip.Entries.Count);
            }
        }
    }

    // A small dark card with a bar, shown for the one launch that has to unpack.
    private sealed class Progress : Form
    {
        private readonly Panel fill = new Panel();

        public Progress(string message)
        {
            Text = "Lumen";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(320, 92);
            BackColor = Color.FromArgb(13, 14, 19);
            try { Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location); }
            catch (Exception) { }
            var label = new Label();
            label.Text = message;
            label.ForeColor = Color.FromArgb(244, 237, 231);
            label.Font = new Font("Segoe UI", 11f);
            label.TextAlign = ContentAlignment.MiddleCenter;
            label.SetBounds(0, 18, 320, 28);
            var track = new Panel();
            track.BackColor = Color.FromArgb(52, 48, 50);
            track.SetBounds(32, 62, 256, 3);
            fill.BackColor = Color.FromArgb(241, 178, 120);
            fill.SetBounds(0, 0, 0, 3);
            track.Controls.Add(fill);
            Controls.Add(label);
            Controls.Add(track);
        }

        public void Reached(int done, int total)
        {
            fill.Width = 256 * done / Math.Max(1, total);
            Application.DoEvents();  // keep the window painted while we work
        }
    }

    private static bool Move(string from, string to)
    {
        for (int attempt = 0; attempt < 10; attempt++)
        {
            try { Directory.Move(from, to); return true; }
            catch (IOException) { Thread.Sleep(300); }
            catch (UnauthorizedAccessException) { Thread.Sleep(300); }
        }
        return false;
    }

    private static void Remove(string folder)
    {
        try { if (Directory.Exists(folder)) Directory.Delete(folder, true); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    // Windows command-line quoting, so arguments arrive as they were given.
    private static string Quote(string[] args)
    {
        var line = new StringBuilder();
        foreach (string arg in args)
        {
            if (line.Length > 0) line.Append(' ');
            line.Append('"');
            int slashes = 0;
            foreach (char c in arg)
            {
                if (c == '\\') { slashes++; continue; }
                line.Append('\\', c == '"' ? slashes * 2 + 1 : slashes);
                slashes = 0;
                line.Append(c);
            }
            line.Append('\\', slashes * 2).Append('"');
        }
        return line.ToString();
    }
}
