using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Drawing;
using System.Diagnostics;
using System.Net.Sockets;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

partial class Station : Form {
    const string Page="https://station.navi.invalid/index.html";
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Home=Environment.GetEnvironmentVariable("NAVI_WINDOWS_HOME") ??
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Navi","Windows");
    static readonly string Runtime=Path.Combine(Home,"runtime");
    static readonly string AppDir=Path.Combine(Root,"app");
    static readonly Encoding Utf8=new UTF8Encoding(false,true);
    static readonly bool Test=Environment.GetEnvironmentVariable("NAVI_HOST_TEST")=="1";
    static JavaScriptSerializer Json(){return new JavaScriptSerializer{MaxJsonLength=8388608};}
    readonly WebView2 browser=new WebView2{Dock=DockStyle.Fill};
    int revision, pending;
    bool received;
    NotifyIcon tray;
    bool quitting;
    Process acerSession;
    void ReleaseAcerSession(){
        var session=acerSession;
        acerSession=null;
        if(session==null)return;
        try{session.StandardInput.Close();}catch(IOException){}
        session.Dispose();
    }
    // Same search as crates/navi-vm/src/interpreter.rs: skip the Store shortcut, then try the standard folders.
    static string Python(){
        // The installer ships a private copy next to the program.
        string own=Path.Combine(Root,@"python\python.exe");
        if(File.Exists(own))return own;
        var found=new List<string>();
        foreach(string part in (Environment.GetEnvironmentVariable("PATH")??"").Split(';')){
            string dir=part.Trim().Trim('"');
            if(dir.Length>2 && dir[1]==':' && dir.Replace('/','\\').IndexOf("\\Microsoft\\WindowsApps",StringComparison.OrdinalIgnoreCase)<0)
                found.Add(dir.TrimEnd('\\')+"\\python.exe");
        }
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var installed=new SortedDictionary<int,string>();
        foreach(string root in new[]{Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),local+"\\Programs\\Python"}){
            int version;
            if(Directory.Exists(root))foreach(string dir in Directory.GetDirectories(root,"Python3*"))
                if(int.TryParse(Path.GetFileName(dir).Substring(7),out version) && version>=11)installed[-version]=dir+"\\python.exe";
        }
        found.AddRange(installed.Values);
        found.Add(local+"\\Python\\bin\\python.exe");
        return found.Find(File.Exists)??"python.exe";
    }
    async Task CheckAcer(bool connect){
        bool created=false;
        try {
            if(connect && (acerSession==null || acerSession.HasExited)){
                ReleaseAcerSession();
                acerSession=Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"wsl.exe"),
                    "-d Debian --exec /usr/bin/cat"){
                    UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,
                    RedirectStandardOutput=true,RedirectStandardError=true});
                created=true;
            }
            var info=new ProcessStartInfo(Python(),"-I -B t3\\acer.py"+(connect && !Test?" --connect":"")){
                WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true};
            using(var check=Process.Start(info)){
                var output=check.StandardOutput.ReadToEndAsync();
                var errors=check.StandardError.ReadToEndAsync();
                await Task.Run(()=>check.WaitForExit());
                string message=await output;
                string error=await errors;
                if(check.ExitCode!=0)throw new IOException(error);
                if(connect && (acerSession==null || acerSession.HasExited))
                    throw new IOException("The Debian session ended. Reconnect the drive before starting T3 OS.");
                if(Test && !message.Contains("Acer verified read-only"))throw new IOException("Unexpected Acer response");
                if(!Test && !IsDisposed)MessageBox.Show(message,"Acer SSD");
            }
        }catch(Exception e){
            if(created)ReleaseAcerSession();
            if(Test)throw;
            if(!IsDisposed)MessageBox.Show(e.Message,"Acer check failed");
        }
    }
    void SetupTray(){
        var menu=new ContextMenuStrip();
        EventHandler restore=delegate {Show();WindowState=FormWindowState.Normal;Activate();};
        menu.Items.Add("Open Navi",null,restore);
        var connect=menu.Items.Add("Open Navi Connect");
        connect.Available=File.Exists(Path.Combine(Root,"anu-bot.exe"));
        connect.Click+=delegate {
            if(MessageBox.Show("Start Navi Connect on loopback? Previously linked accounts and scheduled routines can resume. A separate console opens. Press Ctrl+C there to stop Connect.","Navi Connect",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            try{Process.Start(new ProcessStartInfo(Path.Combine(Root,"anu-bot.exe")){WorkingDirectory=Root,UseShellExecute=true});}
            catch(Exception e){MessageBox.Show(e.Message,"Connect unavailable");}
        };
        var media=new ToolStripMenuItem("Acer SSD");
        menu.Items.Add(media);
        var verify=media.DropDownItems.Add("Check the T3 OS disk");
        var attach=media.DropDownItems.Add("Connect Acer read-only");
        EventHandler checkMedia=async (sender,ev)=>{
            bool mount=sender==attach;
            if(mount && MessageBox.Show("Attach the Acer SA100 to Debian WSL and mount it read-only? Windows may ask for administrator approval and show the drive as Offline. Leave the drive connected during T3 sessions.",
                "Acer SSD",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            media.Enabled=false;
            try{await CheckAcer(mount);}finally{if(!IsDisposed)media.Enabled=true;}
        };
        verify.Click+=checkMedia;attach.Click+=checkMedia;
        var test=menu.Items.Add("Test the browser");
        var gpu=menu.Items.Add("Test graphics and the browser");
        var storage=new ToolStripMenuItem("Open Navi OS and keep changes");
        menu.Items.Add(storage);
        var saved=storage.DropDownItems.Add("Open");
        var recover=storage.DropDownItems.Add("Recover interrupted session");
        var rollback=storage.DropDownItems.Add("Return to last saved disk");
        var power=menu.Items.Add("Shut down Navi OS");
        power.Click+=async delegate {
            power.Enabled=false;
            try {
                if(await Task.Run(()=>MachineState())!="running")throw new IOException("Navi OS is not running.");
                if(MessageBox.Show("Save and shut down Navi OS? Commands that agents are running in it will stop.","Navi",
                    MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes)
                    await Task.Run(()=>StopMachine(false));
            } catch(Exception e){MessageBox.Show(e.Message,"Shut down Navi OS");}
            finally {power.Enabled=true;}
        };
        var hide=menu.Items.Add("Hide the Navi OS window",null,async delegate{
            try{await Task.Run(()=>Resources(null,"os hide"));}catch(Exception e){MessageBox.Show(e.Message,"Navi OS");}
        });
        var console=menu.Items.Add("Open Navi OS and discard changes");
        var small=menu.Items.Add("Quick test (1280 MiB)");
        var setup=menu.Items.Add("Set up Navi OS\u2026");
        setup.Click+=delegate{
            try{Process.Start(new ProcessStartInfo(SetupExe){UseShellExecute=true});}
            catch(Exception e){MessageBox.Show(e.Message,"Navi Setup");}
        };
        // Setup can link an image while Navi is open, so decide each time the menu opens.
        EventHandler names=delegate{
            bool vm=File.Exists(Path.Combine(Root,@"t3\t3_browser.py")), linked=vm && OsLinked();
            bool drive=vm && !linked && File.Exists(Path.Combine(VmRoot,"acer-bridge-v1.qcow2"));
            string os=drive?"T3 OS":"Navi OS";
            media.Available=drive;
            test.Available=gpu.Available=small.Available=storage.Available=power.Available=console.Available=linked || drive;
            hide.Available=linked && File.Exists(Path.Combine(VmRoot,"machine.json"));
            setup.Available=!linked && !drive && File.Exists(SetupExe);
            storage.Text="Open "+os+" and keep changes";
            console.Text="Open "+os+" and discard changes";
            power.Text="Shut down "+os;
            test.Text="Test "+os+": browser";
            gpu.Text="Test "+os+": graphics and browser";
            small.Text="Test "+os+": quick (1280 MiB)";
        };
        menu.Opening+=(o,e)=>names(o,e);
        names(null,null);
        EventHandler run=async (sender,ev)=>{
            bool persistent=sender==saved || sender==recover || sender==rollback;
            bool graphics=sender==gpu, diagnostic=sender==small, interactive=sender==console || persistent;
            string recovery=sender==recover?" --recover":sender==rollback?" --rollback":"";
            string size=diagnostic?"1280 MiB of guest RAM and up to four CPUs":"your saved CPU, RAM and balancing settings";
            string note=graphics?" The GPU test uses your saved selection. A manual choice temporarily sets the Windows graphics preference for this QEMU executable.":"";
            bool linked=OsLinked();
            string os=linked?"Navi OS":"T3 OS";
            if(persistent && linked){
                try{
                    if(await Task.Run(()=>MachineState())=="running"){
                        await Task.Run(()=>Resources(null,"os show"));
                        return;
                    }
                }catch(Exception e){MessageBox.Show(e.Message,"Navi OS");return;}
            }
            string prompt=persistent?"Open "+os+" in its own window and keep your changes? To save, type \"sudo poweroff\" in the window or choose Shut down "+os+" from this menu."+(linked?" Agents in projects you allowed use this same system.":" Closing the window without shutting down can require recovery."):interactive?"Open "+os+" in its own window? Everything you change is discarded when it closes.":"Start "+os+" and run the built-in test? Nothing is saved.";
            if(interactive)prompt+=linked?" You are signed in automatically.":" Sign in with your T3 OS account.";
            if(sender==recover)prompt="Try a copy of the interrupted disk? Recent writes may be incomplete. The interrupted file will be archived. "+prompt;
            if(sender==rollback)prompt="Return to the last saved disk? The unfinished disk will be archived separately. "+prompt;
            if(MessageBox.Show(prompt+" This uses "+size+"."+note+(linked?"":" Leave the drive connected until the result appears."),"Navi",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            bool shared=persistent && linked;
            if(!shared)test.Enabled=gpu.Enabled=small.Enabled=storage.Enabled=console.Enabled=false;
            try {
                string result=await Task.Run(()=>{
                    var info=new ProcessStartInfo(Python(),"-I -B t3\\t3_browser.py "+(persistent?"console --persistent"+recovery+" ":interactive?"console ":"")+"--confirm"+(diagnostic?" --diagnostic":"")+(graphics?" --graphics":"")){
                        WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true,
                        RedirectStandardOutput=true,RedirectStandardError=true};
                    using(var proc=Process.Start(info)){
                        var error=proc.StandardError.ReadToEndAsync();
                        var output=proc.StandardOutput.ReadToEnd();
                        proc.WaitForExit();
                        if(proc.ExitCode!=0)throw new Exception(FirstLine(error.Result));
                        return persistent?os+(output.Contains("\"low_on\": null")||!linked?" shut down and your changes were saved.":" shut down because this PC was low on memory or disk space. Your changes were saved."):interactive?os+" closed. Changes were discarded.":output;
                    }
                });
                MessageBox.Show(result,"Navi");
            } catch(Exception e){MessageBox.Show(e.Message,os+" stopped");}
            finally {if(!shared)test.Enabled=gpu.Enabled=small.Enabled=storage.Enabled=console.Enabled=true;}
        };
        test.Click+=run;gpu.Click+=run;small.Click+=run;console.Click+=run;saved.Click+=run;recover.Click+=run;rollback.Click+=run;
        menu.Items.Add("Quit and stop sessions",null,async delegate {
            if(!media.Enabled){MessageBox.Show("Wait for the Acer check to finish.");return;}
            if(!test.Enabled){MessageBox.Show("Close the Navi OS window or wait for the test to finish before quitting.");return;}
            bool machine=false;
            try{machine=File.Exists(Path.Combine(VmRoot,"machine.json")) && await Task.Run(()=>MachineState())!="stopped";}catch(Exception){}
            if(MessageBox.Show("Stop all running Station sessions and exit?"+(machine?" Navi OS will be saved and shut down.":""),"Navi",
                MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            if(machine){
                try{await Task.Run(()=>StopMachine(true));}
                catch(Exception ex){MessageBox.Show(ex.Message+" Navi stays open so nothing is lost.","Navi OS");return;}
            }
            try {await Task.Run(()=>Call(Json().Serialize(new {op="station_exit", @params=new {confirm=true}}),5000));}
            catch(Exception ex){MessageBox.Show(ex.Message);}
            quitting=true;Close();
        });
        tray=new NotifyIcon{Text="Navi Console",Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath),ContextMenuStrip=menu,Visible=true};
        tray.DoubleClick+=restore;
        FormClosing+=(o,e)=>{if(!quitting && e.CloseReason==CloseReason.UserClosing){e.Cancel=true;Hide();}};
        FormClosed+=delegate {ReleaseAcerSession();tray.Dispose();};
    }
    public Station(){
        Text="Navi Console"; Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath); Width=1240; Height=810; MinimumSize=new Size(750,500);
        BackColor=Color.FromArgb(8,14,25);
        if(Test){Opacity=0;ShowInTaskbar=false;}
        Controls.Add(browser);
        VisibleChanged+=delegate{if(!Visible)HaltVoice();};
        FormClosed+=delegate{ReleaseVoice();};
        Shown+=async delegate {
            try {
                if(Test && Environment.GetEnvironmentVariable("NAVI_ACER_TEST")=="1"){
                    await CheckAcer(false);
                    await CheckAcer(true);
                    var holder=acerSession;
                    holder.StandardInput.Close();
                    if(!holder.WaitForExit(8000) || holder.ExitCode!=0)throw new IOException("Debian session did not end cleanly");
                    holder.Dispose();
                    acerSession=null;
                    Close();
                    return;
                }
                await Start();
            }catch(Exception e){ReleaseAcerSession();Fail(e.ToString());}
        };
    }
    void Fail(string msg){
        Directory.CreateDirectory(Home);
        File.WriteAllText(Path.Combine(Home,"host-error.log"),msg);
        Environment.ExitCode=1;
        if(!Test) MessageBox.Show(msg,"Navi Station",MessageBoxButtons.OK,MessageBoxIcon.Error);
        Close();
    }
    static string Call(string req,int timeout){
        var parts=File.ReadAllLines(Path.Combine(Runtime,"station.sock"));
        if(parts.Length!=3 || parts[0]!="NAVI-WIN-IPC-V1" || !parts[1].StartsWith("127.0.0.1:") || parts[2].Length!=64)
            throw new IOException("Invalid station endpoint");
        using(var client=new TcpClient()){
            client.ReceiveTimeout=timeout;client.SendTimeout=4000;
            client.Connect(System.Net.IPAddress.Loopback,int.Parse(parts[1].Substring(10)));
            using(var stream=client.GetStream()){
                byte[] msg=Utf8.GetBytes("AUTH "+parts[2]+"\n"+req+"\n");
                stream.Write(msg,0,msg.Length);
                using(var mem=new MemoryStream()){
                    byte[] b=new byte[16384];int count;
                    while((count=stream.Read(b,0,b.Length))>0){
                        if(mem.Length+count>8388608)throw new IOException("Reply too large");
                        int n=Array.IndexOf(b,(byte)10,0,count);
                        mem.Write(b,0,n<0?count:n);
                        if(n>=0)return Utf8.GetString(mem.ToArray());
                    }
                    throw new IOException("No reply");
                }
            }
        }
    }
    static readonly string VmRoot=Environment.GetEnvironmentVariable("NAVI_VM_ROOT") ??
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Navi","t3");
    // Setup keeps itself next to the installed builds.
    static readonly string SetupExe=Path.Combine(Path.GetDirectoryName(Root.TrimEnd('\\')),"Navi Setup.exe");
    static bool OsLinked(){
        return File.Exists(Path.Combine(VmRoot,"navi-os.json")) || File.Exists(Path.Combine(VmRoot,"navi-os-base.qcow2"));
    }
    static void RequireVm(){
        if(!File.Exists(Path.Combine(Root,"navi-vm.exe")))
            throw new IOException("Navi VM is not installed. Open Navi Setup to add it.");
    }
    static string JobId(object values){
        var options=values as Dictionary<string,object>;
        object id;
        Guid parsed;
        if(options==null || !options.TryGetValue("task",out id) || !Guid.TryParseExact(id as string,"N",out parsed))
            throw new IOException("Unknown job");
        return parsed.ToString("N");
    }
    // A job can run for minutes. Report an early refusal, otherwise let it work.
    static string Dispatch(string id){
        RequireVm();
        var child=Process.Start(new ProcessStartInfo(Path.Combine(Root,"navi-vm.exe"),"dispatch --confirm --task "+id){
            UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Root,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true});
        child.StandardInput.Close();
        var output=child.StandardOutput.ReadToEndAsync();
        var errors=child.StandardError.ReadToEndAsync();
        if(child.WaitForExit(4000)){
            int code=child.ExitCode;
            child.Dispose();
            if(code!=0)throw new IOException(FirstLine(errors.Result));
        }else Task.Run(()=>{child.WaitForExit();output.Wait();errors.Wait();child.Dispose();});
        return "{\"ok\":true,\"result\":{\"started\":true}}";
    }
    static string MachineState(){string id;return MachineState(out id);}
    static string MachineState(out string generation){
        var state=(Dictionary<string,object>)Json().Deserialize<Dictionary<string,object>>(Resources(null,"os state"))["result"];
        object id;
        Guid parsed;
        generation=state.TryGetValue("generation",out id) && Guid.TryParseExact(id as string,"N",out parsed)?parsed.ToString("N"):null;
        return (string)state["state"];
    }
    static void StopMachine(bool wait){
        string id;
        var clock=Stopwatch.StartNew();
        string state=MachineState(out id);
        while(id==null && state!="stopped"){
            if(clock.ElapsedMilliseconds>15000)throw new IOException("Navi OS is still starting. Try again in a moment.");
            System.Threading.Thread.Sleep(400);
            state=MachineState(out id);
        }
        if(state=="stopped")return;
        Resources(null,"stop --confirm --generation "+id);
        while(wait && MachineState()!="stopped"){
            if(clock.ElapsedMilliseconds>210000)throw new IOException("Navi OS has not shut down yet.");
            System.Threading.Thread.Sleep(700);
        }
    }
    static string MachineCommand(object values){
        RequireVm();
        var options=values as Dictionary<string,object>;
        string action=options==null?null:options["action"] as string;
        if(action=="start"){
            if(!OsLinked())throw new IOException("Navi OS is not linked. Open Navi Setup to add it.");
            return Call("{\"op\":\"navi_os_start\"}",8000);
        }
        if(action=="show")return Resources(null,"os show");
        if(action!="stop")throw new IOException("Unknown Navi OS action");
        StopMachine(false);
        return "{\"ok\":true,\"result\":{}}";
    }
    static string DecideProject(object values){
        var options=values as Dictionary<string,object>;
        string id=options==null?"":options["project"] as string ?? "",state=options==null?"":options["state"] as string,name="";
        if(!System.Text.RegularExpressions.Regex.IsMatch(id,"\\Aprj-[0-9a-f]{8}\\z"))throw new IOException("Unknown project");
        if(state!="allowed" && state!="declined")throw new IOException("Unknown answer");
        foreach(char c in options["name"] as string ?? "")name+=c=='"' || c=='\\' || c<' '?' ':c;
        return Resources(null,"os decide --confirm --project-id "+id+" --state "+state+" --name=\""+name+"\"");
    }
    static string FirstLine(string text){
        foreach(string line in text.Split('\n'))if(line.Trim().Length>0 && !line.StartsWith("usage:"))return line.Trim();
        return "The virtual machine request failed";
    }
    // Tell the owner when an agent has added a job. Watching the queue file costs nothing while idle.
    void WatchJobs(){
        if(!File.Exists(Path.Combine(Root,"navi-vm.exe")))return;
        Directory.CreateDirectory(VmRoot);
        var seen=new HashSet<string>();
        bool first=true;
        var delay=new Timer{Interval=700};
        var watch=new FileSystemWatcher(VmRoot,"assignments.sqlite*"){NotifyFilter=NotifyFilters.LastWrite|NotifyFilters.Size|NotifyFilters.FileName,SynchronizingObject=this};
        var asks=new FileSystemWatcher(VmRoot,"projects.json"){NotifyFilter=NotifyFilters.LastWrite|NotifyFilters.FileName,SynchronizingObject=this};
        FileSystemEventHandler changed=delegate{if(!delay.Enabled)delay.Start();};
        watch.Changed+=changed;watch.Created+=changed;
        asks.Changed+=changed;asks.Created+=changed;asks.Renamed+=delegate{changed(null,null);};
        bool os=false;
        delay.Tick+=async delegate{
            delay.Stop();
            try{
                var reply=await Task.Run(()=>Resources(null,"dashboard"));
                var data=(Dictionary<string,object>)Json().Deserialize<Dictionary<string,object>>(reply)["result"];
                int added=0;
                foreach(Dictionary<string,object> job in (System.Collections.IEnumerable)data["queue"])
                    if((string)job["state"]=="queued" && seen.Add((string)job["id"]) && !first)added++;
                string asking=null;
                foreach(var entry in (Dictionary<string,object>)data["projects"]){
                    var project=(Dictionary<string,object>)entry.Value;
                    if((string)project["state"]!="asked")seen.Remove(entry.Key);
                    else if(seen.Add(entry.Key))asking=(string)project["name"];
                }
                first=false;
                if(asking!=null){
                    if(Test)File.WriteAllText(Path.Combine(Home,"asked.txt"),asking);
                    else if(!IsDisposed){
                        os=true;
                        tray.ShowBalloonTip(15000,"Navi","Agents in "+asking+" want to work freely in Navi OS. Click to allow it or not.",ToolTipIcon.Info);
                    }
                    return;
                }
                os=false;
                if(added>0 && Test)File.WriteAllText(Path.Combine(Home,"notice.txt"),added.ToString());
                else if(added>0 && !IsDisposed)tray.ShowBalloonTip(15000,"Navi",
                    "A virtual machine job is waiting for your approval. Click to review it.",ToolTipIcon.Info);
            }catch(Exception){/* The Jobs list shows the reason when it is opened. */}
        };
        if(!Test)tray.BalloonTipClicked+=async delegate{
            Show();WindowState=FormWindowState.Normal;Activate();
            await browser.CoreWebView2.ExecuteScriptAsync("window.naviJobs?.("+(os?"true":"false")+")");
        };
        FormClosed+=delegate{watch.Dispose();asks.Dispose();delay.Dispose();};
        watch.EnableRaisingEvents=asks.EnableRaisingEvents=true;
        delay.Start();
    }
    static string Resources(object values,string operation){
        RequireVm();
        string args=operation;
        if(operation=="result" || operation=="cancel"){
            args=operation+" --task "+JobId(values);
            values=null;
        }else        if(operation=="os_settings")args="os-settings";
        else if(operation=="os_settings_save")args="os-settings --config -";
        else if(values!=null)args="settings --resources -";
        var info=new ProcessStartInfo(Path.Combine(Root,"navi-vm.exe"),args){
            UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Root,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true};
        using(var child=Process.Start(info)){
            if(values!=null)child.StandardInput.Write(Json().Serialize(values));
            child.StandardInput.Close();
            var output=child.StandardOutput.ReadToEndAsync();
            var errors=child.StandardError.ReadToEndAsync();
            if(!child.WaitForExit(12000))throw new IOException("VM settings timed out");
            if(child.ExitCode!=0)throw new IOException(FirstLine(errors.Result));
            return Json().Serialize(new {ok=true,result=Json().DeserializeObject(output.Result)});
        }
    }
    async Task Start(){
        Directory.CreateDirectory(Home);
        var psi=new ProcessStartInfo(Path.Combine(Root,"navid.exe"),"serve"){
            WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true};
        psi.EnvironmentVariables["NAVI_APP_DIR"]=AppDir;
        psi.EnvironmentVariables["NAVI_RUNTIME_DIR"]=Runtime;
        psi.EnvironmentVariables["NAVI_DATA_DIR"]=Path.Combine(Home,"data");
        bool connected=false;
        for(int i=0;i<70;i++){
            try {
                var ping=await Task.Run(()=>Call("{\"op\":\"ping\"}",1200));
                if((bool)Json().Deserialize<Dictionary<string,object>>(ping)["ok"]){connected=true;break;}
            }catch(Exception){}
            if(i==0 && !Test)Process.Start(psi);
            await Task.Delay(120);
        }
        if(!connected)throw new IOException("Cannot reach Navi Station");
        var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Home,"WebView2"));
        await browser.EnsureCoreWebView2Async(env);
        var core=browser.CoreWebView2;
        core.Settings.AreDevToolsEnabled=false;
        core.Settings.AreHostObjectsAllowed=false;
        core.Settings.AreDefaultContextMenusEnabled=false;
        core.Settings.IsStatusBarEnabled=false;
        core.SetVirtualHostNameToFolderMapping("station.navi.invalid",Path.Combine(AppDir,"ui"),CoreWebView2HostResourceAccessKind.Deny);
        core.NavigationStarting+=(o,e)=>{if(e.Uri!=Page)e.Cancel=true;else revision++;};
        core.NewWindowRequested+=(o,e)=>{e.Handled=true;};
        core.PermissionRequested+=(o,e)=>{e.State=CoreWebView2PermissionState.Deny;};
        core.WebMessageReceived+=Message;
        await core.AddScriptToExecuteOnDocumentCreatedAsync(File.ReadAllText(Path.Combine(Root,"bridge.js")));
        if(!Test)SetupTray();
        WatchJobs();
        core.Navigate(Page);
        if(Test){
            for(int i=0;i<80;i++){
                await Task.Delay(200);
                if(!received)continue;
                var check=await core.ExecuteScriptAsync("({host:!!window.navi,scene:!!window.naviScene,ready:!document.body.classList.contains('booting'),status:!!snapshot})");
                File.WriteAllText(Path.Combine(Home,"check.json"),check);
                if(i>12 && check.Contains("\"scene\":true") && check.Contains("\"ready\":true") && check.Contains("\"status\":true")){
                    var reconnect=Environment.GetEnvironmentVariable("NAVI_TEST_RECONNECT");
                    if(!String.IsNullOrEmpty(reconnect)){
                        var id=Json().Serialize(reconnect);
                        var marker=Environment.GetEnvironmentVariable("NAVI_TEST_SECOND")=="1"?"80429":"67321";
                        for(int attempt=0;attempt<50;attempt++){
                            var found=await core.ExecuteScriptAsync(
                                "(()=>{const s=snapshot?.sessions?.find(s=>s.id==="+id+"&&s.running&&s.profile==='terminal');"+
                                "if(!s)return false;if(termSession!==s.id)openTerminal(s);"+
                                "if(!terminalAttached||!term)return false;const b=term.buffer.active;"+
                                "for(let n=0;n<b.length;n++){if(b.getLine(n)?.translateToString(true).includes('"+marker+"'))return true;}return false;})()");
                            if(found=="true"){
                                File.WriteAllText(Path.Combine(Home,"reconnected.txt"),reconnect+" "+marker);
                                Close();return;
                            }
                            await Task.Delay(150);
                        }
                        Fail("Session output missing from WebView2 terminal");return;
                    }
                    using(var stream=File.Create(Path.Combine(Home,"station.png")))
                        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream);
                    var draft=await core.ExecuteScriptAsync("(()=>{const f=commandInput(),previous=f.value; f.value='Existing';window.dispatchEvent(new CustomEvent('navi-dictation',{detail:{text:'test draft'}}));const ok=windowsSpeech&&f.value==='Existing test draft'&&!dictating&&!readAloud;f.value=previous;f.dispatchEvent(new Event('input',{bubbles:true}));return ok})()");
                    if(draft!="true"){Fail("Windows voice draft did not round trip");return;}
                    await core.ExecuteScriptAsync("document.getElementById('settings-button').click()");
                    for(int n=0;n<40;n++){
                        await Task.Delay(150);
                        var state=await core.ExecuteScriptAsync("document.getElementById('vm-check').textContent");
                        if(!state.Contains("logical processors"))continue;
                        File.WriteAllText(Path.Combine(Home,"settings-check.json"),state);
                        using(var ss=File.Create(Path.Combine(Home,"settings.png")))
                            await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,ss);
                        if (Environment.GetEnvironmentVariable("NAVI_VM_ROOT") == Path.Combine(Home,"vm")) {
                            await core.ExecuteScriptAsync("document.getElementById('vm-dynamic').checked=false;document.getElementById('vm-ram').value='4';document.getElementById('vm-cpu').value='7';document.getElementById('vm-gpu').value='AMD';document.getElementById('vm-save').click()");
                            for(int t=0;t<40;t++){
                                await Task.Delay(150);
                                var result=await core.ExecuteScriptAsync("document.getElementById('vm-message').textContent");
                                if(!result.Contains("settings saved"))continue;
                                File.WriteAllText(Path.Combine(Home,"save.json"),result);
                                await core.ExecuteScriptAsync("document.getElementById('vm-details').open=true");
                                foreach(string expected in new[]{"Accepting jobs","New jobs paused","Accepting jobs"}){
                                    bool found=false;
                                    for(int step=0;step<35;step++){
                                        await Task.Delay(160);
                                        var label=await core.ExecuteScriptAsync("document.getElementById('vm-pause').disabled?'':document.getElementById('vm-state').textContent");
                                        if(label.Contains(expected)){found=true;break;}
                                    }
                                    if(!found){Fail("VM dashboard state missing: "+expected);return;}
                                    if(expected=="Accepting jobs" && File.Exists(Path.Combine(Home,"paused.json")))break;
                                    await core.ExecuteScriptAsync("document.getElementById('vm-pause').click()");
                                    if(expected=="New jobs paused")File.WriteAllText(Path.Combine(Home,"paused.json"),"true");
                                }
                                var job=Environment.GetEnvironmentVariable("NAVI_TEST_JOB");
                                if(!String.IsNullOrEmpty(job)){
                                    string row="document.querySelector('[data-job=\""+job+"\"]')";
                                    // Run stays disabled until the script has been shown.
                                    if(await core.ExecuteScriptAsync(row+"?.querySelectorAll('button')[1].disabled")!="true"){Fail("Job could run unread");return;}
                                    await core.ExecuteScriptAsync(row+".querySelector('button').click()");
                                    string stage="read";
                                    for(int beat=0;beat<250 && stage!="done";beat++){
                                        await Task.Delay(200);
                                        if(stage=="read" && await core.ExecuteScriptAsync(row+"?.querySelector('pre').textContent.includes('ran after approval')&&!"+row+".querySelectorAll('button')[1].disabled")=="true"){
                                            using(var js=File.Create(Path.Combine(Home,"jobs.png")))
                                                await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,js);
                                            await core.ExecuteScriptAsync(row+".querySelectorAll('button')[1].click()");
                                            stage="run";
                                        }else if(stage=="run" && await core.ExecuteScriptAsync(row+"?.textContent.includes('finished')")=="true")stage="done";
                                    }
                                    // A job added while Navi is open must raise a notice.
                                    using(var add=Process.Start(new ProcessStartInfo(Path.Combine(Root,"navi-vm.exe"),"enqueue --kind python"){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true})){
                                        add.StandardInput.Write("print(2)");add.StandardInput.Close();
                                        await Task.Run(()=>add.WaitForExit());
                                    }
                                    for(int beat=0;beat<40 && !File.Exists(Path.Combine(Home,"notice.txt"));beat++)await Task.Delay(200);
                                    if(!File.Exists(Path.Combine(Home,"notice.txt"))){Fail("No notice for a waiting job");return;}
                                    if(stage!="done"){Fail("Job list stopped at: "+stage+" "+await core.ExecuteScriptAsync("document.getElementById('vm-message').textContent"));return;}
                                }
                                var asked=Environment.GetEnvironmentVariable("NAVI_TEST_PROJECT");
                                if(!String.IsNullOrEmpty(asked)){
                                    string entry="document.querySelector('[data-project=\""+asked+"\"]')";
                                    await core.ExecuteScriptAsync("window.naviJobs(true)");
                                    string seenText="";
                                    foreach(string phase in new[]{"Waiting for you","works freely","asks you first"}){
                                        bool reached=false;
                                        for(int beat=0;beat<60 && !reached;beat++){
                                            await Task.Delay(200);
                                            seenText=await core.ExecuteScriptAsync(entry+"?.querySelector('p').textContent");
                                            reached=seenText.Contains(phase);
                                        }
                                        if(!reached){Fail("Project permission did not reach '"+phase+"': "+seenText+await core.ExecuteScriptAsync("document.getElementById('navios-message').textContent"));return;}
                                        if(phase=="works freely"){
                                            for(int beat=0;beat<30 && await core.ExecuteScriptAsync("document.getElementById('navios-internet').checked")!="true";beat++)await Task.Delay(200);
                                            if(await core.ExecuteScriptAsync("document.getElementById('navios-internet').checked")!="true"){Fail("Internet setting not shown after allowing a project");return;}
                                            using(var shot=File.Create(Path.Combine(Home,"navi-os.png")))
                                                await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,shot);
                                            File.Copy(Path.Combine(VmRoot,"projects.json"),Path.Combine(Home,"allowed.json"),true);
                                        }
                                        if(phase!="asks you first")await core.ExecuteScriptAsync(entry+".querySelector('button').click()");
                                    }
                                    if(!File.Exists(Path.Combine(Home,"asked.txt"))){Fail("No notice for a project that asked");return;}
                                }
                                var linked=await core.ExecuteScriptAsync("(()=>{const box=id=>document.querySelector('[data-id='+id+'] .project-progress-link');if(!box('codex')||box('codex').checked||!box('claude').checked||!box('opencode').checked)return false;box('codex').click();box('claude').click();document.getElementById('settings-form').requestSubmit();return true;})()");
                                if(linked!="true"){Fail("Missing agent progress controls");return;}
                                for(int pass=0;pass<40;pass++){
                                    await Task.Delay(150);
                                    if(await core.ExecuteScriptAsync("document.getElementById('settings-dialog').open")=="false"){
                                        Close();return;
                                    }
                                }
                                Fail("Agent settings did not save");return;
                            }
                            Fail("Save settings failed");return;
                        }
                        Close();return;
                    }
                    Fail("Could not load VM settings");return;
                }
            }
            Fail("No live station status within 16 seconds");
        }
    }
    async void Message(object sender,CoreWebView2WebMessageReceivedEventArgs e){
        if(e.Source!=Page || browser.CoreWebView2.Source!=Page)return;
        int page=revision;
        object ticket=null;
        var json=Json();
        try{
            var m=json.Deserialize<Dictionary<string,object>>(e.WebMessageAsJson);
            var kind=(string)m["type"];
            m.TryGetValue("ticket",out ticket);
            string payload;
            if(kind=="rpc"){
                var req=(Dictionary<string,object>)m["request"];
                var op=(string)req["op"];
                if(pending>=34 || (pending>=32 && op!="cancel" && op!="session_interrupt"))
                    throw new IOException("Too many requests");
                string body=json.Serialize(req);
                pending++;
                try {
                    if(op=="windows_dictate" || op=="windows_speak" || op=="windows_speech_cancel" || op=="windows_speech_finish"){
                        var options=req["params"] as Dictionary<string,object>;
                        string text=op=="windows_speak"?(string)options["text"]:"";
                        payload=SpeechCommand(op,text);
                        if(payload=="{}")payload="{\"ok\":true,\"result\":{}}";
                    }else if(op=="windows_vm_project" || op=="windows_vm_machine" || op=="windows_vm_doctor" || op=="windows_vm_save" || op=="windows_vm_dashboard" || op=="windows_vm_pause" || op=="windows_vm_resume" || op=="windows_vm_os_settings" || op=="windows_vm_os_settings_save" || op=="windows_vm_result" || op=="windows_vm_cancel" || op=="windows_vm_dispatch"){
                        bool job=op=="windows_vm_project" || op=="windows_vm_machine" || op=="windows_vm_result" || op=="windows_vm_cancel" || op=="windows_vm_dispatch";
                        object values=(job || op=="windows_vm_save" || op=="windows_vm_os_settings_save")?req["params"]:null;
                        if((op=="windows_vm_save" || op=="windows_vm_os_settings_save") && values==null)throw new IOException("Missing VM settings");
                        string operation=op.Substring("windows_vm_".Length);
                        payload=await Task.Run(()=>operation=="dispatch"?Dispatch(JobId(values)):operation=="project"?DecideProject(values):operation=="machine"?MachineCommand(values):Resources(values,operation));
                    }else payload=await Task.Run(()=>Call(body,op=="command"?1830000:45000));
                }
                finally{pending--;}
                if(op=="status")received=true;
            }else if(kind=="pick-folder"){
                using(var dialog=new FolderBrowserDialog()){
                    var path=dialog.ShowDialog(this)==DialogResult.OK?dialog.SelectedPath:null;
                    payload=json.Serialize(new {ok=true,result=new {path=path}});
                }
            }else if(kind=="fullscreen"){
                bool on=FormBorderStyle==FormBorderStyle.None;
                var mode=m.ContainsKey("mode")?(string)m["mode"]:"toggle";
                bool full=mode=="on" || (mode!="off" && !on);
                WindowState=FormWindowState.Normal;
                FormBorderStyle=full?FormBorderStyle.None:FormBorderStyle.Sizable;
                if(full)WindowState=FormWindowState.Maximized;
                return;
            }else if(kind=="extension-folder"){
                Process.Start("explorer.exe","\""+Path.Combine(AppDir,"chromium")+"\"");return;
            }else if(kind=="reload"){browser.Reload();return;}
            else return;
            if(page==revision && !IsDisposed)
                browser.CoreWebView2.PostWebMessageAsJson("{\"ticket\":"+json.Serialize(ticket)+",\"payload\":"+payload+"}");
        }catch(Exception ex){
            if(!IsDisposed && page==revision)browser.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {ticket=ticket,payload=new {ok=false,error=ex.Message}}));
        }
    }
    [STAThread] static void Main(){
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if(Test && Environment.GetEnvironmentVariable("NAVI_SPEECH_TEST")=="1"){
            try{SpeechTest();}catch(Exception ex){Directory.CreateDirectory(Home);File.WriteAllText(Path.Combine(Home,"speech-error.log"),ex.ToString());Environment.ExitCode=1;}
            return;
        }
        if(Test && Environment.GetEnvironmentVariable("NAVI_PRIVATE_TEST")=="1"){
            try{PrivateStation.Smoke();}catch(Exception ex){Directory.CreateDirectory(Home);File.WriteAllText(Path.Combine(Home,"private-error.log"),ex.ToString());Environment.ExitCode=1;}
            return;
        }
        if(!Test){
            var scope=PrivateStation.Choose();
            if(scope==DialogResult.Yes){PrivateStation.Open();return;}
            if(scope!=DialogResult.No)return;
        }
        Application.Run(new Station());
    }
}
