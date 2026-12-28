using System;
using System.IO;
using System.Drawing;
using System.Windows.Forms;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Collections.Generic;
using System.Web.Script.Serialization;

class PrivateStation : Form {
    static readonly string Folder=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"sandbox");
    readonly FlowLayoutPanel panel=new FlowLayoutPanel {Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true,Padding=new Padding(22)};
    readonly Label feedback;
    readonly Button start,practice,stop,manual;
    bool busy,online;
    Label Line(string text,int size,int height){
        var l=new Label {Text=text,Font=new Font("Segoe UI",size),Width=474,Height=height,Margin=new Padding(0,4,0,4)};
        panel.Controls.Add(l); return l;
    }
    Button Action(string text){
        var b=new Button {Text=text,Width=466,Height=42,FlatStyle=FlatStyle.Flat,BackColor=Color.FromArgb(29,48,68),TextAlign=ContentAlignment.MiddleLeft,Padding=new Padding(12,0,0,0),Margin=new Padding(0,4,0,4)};
        b.FlatAppearance.BorderColor=Color.FromArgb(54,83,110);
        panel.Controls.Add(b);return b;
    }
    PrivateStation(bool choose){
        Text=choose?"Navi Station  /  Choose workspace":"Navi Station  /  Sandbox";
        BackColor=Color.FromArgb(11,20,31);ForeColor=Color.White;
        Font=new Font("Segoe UI",10);StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;
        ClientSize=new Size(530,choose?360:480);
        Controls.Add(panel);
        Line(choose?"NAVI    /    STATION":"NAVI    /    SANDBOX",10,22).ForeColor=Color.FromArgb(113,224,209);
        Line(choose?"Choose a workspace":"Private workspace",20,46);
        if(choose){
            Line("Sandbox keeps a separate Linux profile in Debian. This PC runs tools with your Windows account permissions. Open only trusted projects.",10,60);
            var sandbox=Action("Sandbox     ·     Private Linux profile");
            sandbox.Enabled=File.Exists(Path.Combine(Folder,"sandbox.py"));
            sandbox.DialogResult=DialogResult.Yes;
            Action("This PC     ·     Personal Windows station").DialogResult=DialogResult.No;
            var cancel=Action("Cancel");cancel.DialogResult=DialogResult.Cancel;CancelButton=cancel;
            return;
        }
        Line("Default profile    ·    Offline by default\nThe personal desktop, agent terminals and Windows files stay detached. Closing this window leaves the sandbox running.",10,68);
        start=Action("Connect to sandbox");practice=Action("Test private Firefox");manual=Action("Open private browser…");stop=Action("Stop sandbox and keep profile");
        manual.Click+=async delegate {await OpenManual();};
        feedback=Line("",10,74);
        start.Click+=async delegate {await Run("start");};
        practice.Click+=async delegate {await Run("practice");};
        stop.Click+=async delegate {await Run("stop");};
        Shown+=async delegate {await Run("start");};
        FormClosing+=(s,e)=>{
            if((busy || online) && e.CloseReason==CloseReason.UserClosing){
                e.Cancel=true;
                if(online)feedback.Text="Close the private browser or stop the sandbox before closing this window.";
            }
        };
    }
    public static DialogResult Choose(){
        using(var f=new PrivateStation(true))return f.ShowDialog();
    }
    public static void Open(){Application.Run(new PrivateStation(false));}
    static ProcessStartInfo Helper(string action,string profile){
        return new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"wsl.exe"),
            "-d Debian -u root --exec /usr/bin/setpriv --reuid=61041 --regid=61041 --clear-groups --no-new-privs /usr/bin/env -i HOME=/var/lib/navi-windows PATH=/usr/bin:/bin LANG=C.UTF-8 /usr/bin/python3 -I -B sandbox.py "+action+" "+profile){
            WorkingDirectory=Folder,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
    }
    static Dictionary<string,object> InvokeHelper(string action,string profile){
        using(var p=Process.Start(Helper(action,profile))){
            var output=p.StandardOutput.ReadToEndAsync();
            var errors=p.StandardError.ReadToEndAsync();
            if(!p.WaitForExit(52000)){p.Kill();throw new IOException("Workspace verification timed out.");}
            var text=output.Result.Trim();
            if(!text.StartsWith("{"))throw new IOException("Debian sandbox unavailable. Check WSL and the private runtime.");
            var reply=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(text);
            if(reply.ContainsKey("error"))throw new IOException((string)reply["error"]);
            if(p.ExitCode!=0)throw new IOException(errors.Result);
            if(action=="stop"){
                if(!true.Equals(reply["stopped"]))throw new IOException("Stop was not confirmed.");
            }else if(!true.Equals(reply["verified"]) || !profile.Equals(reply["name"]) || !"sandbox".Equals(reply["mode"]))
                throw new IOException("Private workspace verification failed.");
            if(action=="practice" && (!"settings".Equals(reply["opened"]) || !true.Equals(reply["ready"])))
                throw new IOException("Firefox readback failed.");
            return reply;
        }
    }
    async Task OpenManual(){
        if(online || busy)return;
        string[] names;
        using(var prompt=new Form{Text="Private browser access",StartPosition=FormStartPosition.CenterParent,ClientSize=new Size(510,165),FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false}){
            var hint=new Label{Text="Enter up to eight public HTTPS hostnames separated by commas. The first host opens in Firefox. Enter credentials only in Firefox.",Left=16,Top=15,Width=470,Height=40};
            var input=new TextBox{Left=16,Top=64,Width=465,MaxLength=2040};
            var cancel=new Button{Text="Cancel",Left=285,Top=110,Width=90,DialogResult=DialogResult.Cancel};
            var review=new Button{Text="Review",Left=389,Top=110,Width=90,DialogResult=DialogResult.OK};
            prompt.Controls.AddRange(new Control[]{hint,input,cancel,review});
            prompt.CancelButton=cancel;
            if(prompt.ShowDialog(this)!=DialogResult.OK)return;
            names=input.Text.Split(',');
            var seen=new HashSet<string>();
            for(int i=0;i<names.Length;i++){
                var n=names[i]=names[i].Trim().ToLowerInvariant();
                if(names.Length>8 || n.Length>253 || !seen.Add(n) || !System.Text.RegularExpressions.Regex.IsMatch(n,@"\A(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*\z")){
                    MessageBox.Show(this,"Use one to eight distinct public hostnames without paths or wildcards.");return;
                }
            }
        }
        if(MessageBox.Show(this,"Allow HTTPS connections to the public IP addresses resolved for these hosts?\n\n"+String.Join("\n",names)+"\n\nSites can share IP addresses. Access ends when Firefox closes, the sandbox stops or 30 minutes pass. Private cookies persist.","Review private browser access",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
        online=true;manual.Enabled=practice.Enabled=false;
        feedback.Text="Opening a separate Firefox window…";
        try{
            var info=Helper("manual","default");info.RedirectStandardInput=true;
            using(var p=Process.Start(info)){
                var json=new JavaScriptSerializer();
                var errors=p.StandardError.ReadToEndAsync();
                p.StandardInput.WriteLine(json.Serialize(new {confirm=true,hosts=names}));
                p.StandardInput.Close();
                var first=await p.StandardOutput.ReadLineAsync();
                if(String.IsNullOrEmpty(first))throw new IOException("Private display unavailable.");
                var reply=json.Deserialize<Dictionary<string,object>>(first);
                if(reply.ContainsKey("error"))throw new IOException((string)reply["error"]);
                if(!"opened".Equals(reply["event"]) || !"default".Equals(reply["name"]) || !"manual".Equals(reply["scope"]) || !"sandbox".Equals(reply["mode"]) || !true.Equals(reply["window_verified"]))throw new IOException("Firefox window was not verified.");
                feedback.Text="Private Firefox is open. Close it to end the grant.";
                string final=await p.StandardOutput.ReadLineAsync();
                await Task.Run(()=>p.WaitForExit());
                if(p.ExitCode!=0 || final==null || !true.Equals(json.Deserialize<Dictionary<string,object>>(final)["closed"]))throw new IOException("Browser ended without a clean closure report. Stop the sandbox.");
                feedback.Text="Private browser closed. Network access ended.";
            }
        }catch(Exception ex){feedback.Text=ex.Message;}
        finally{online=false;if(!IsDisposed && !busy)manual.Enabled=practice.Enabled=true;}
    }
    async Task Run(string action){
        if(busy)return;
        busy=true;
        start.Enabled=practice.Enabled=manual.Enabled=stop.Enabled=false;
        feedback.Text=action=="practice"?"Checking the offline Settings page…":action=="start"?"Verifying Linux isolation…":"Stopping sandbox…";
        try {
            var result=await Task.Run(()=>InvokeHelper(action,"default"));
            if(action=="stop"){busy=false;Close();return;}
            feedback.Text=action=="start"?"Verified six Linux namespaces. The private station is ready.":
                "Settings opened and verified in "+result["elapsed_ms"]+" ms, excluding startup.\n"+(true.Equals(result["returning_fixture_user"])?"The private test cookie persisted.":"First visit in this profile.");
            practice.Enabled=manual.Enabled=stop.Enabled=true;
        }catch(Exception ex){feedback.Text=ex.Message;start.Enabled=stop.Enabled=true;}
        finally{busy=false;}
    }
    public static void Smoke(){
        string profile="test-"+Guid.NewGuid().ToString("N").Substring(0,12);
        var a=InvokeHelper("start",profile);
        try{
            if(true.Equals(InvokeHelper("practice",profile)["returning_fixture_user"]))throw new IOException("Unexpected profile data");
            InvokeHelper("stop",profile);
            var b=InvokeHelper("start",profile);
            if(a["boot"].Equals(b["boot"]) || !true.Equals(InvokeHelper("practice",profile)["returning_fixture_user"]))throw new IOException("Restart or persistence failed");
        }finally{InvokeHelper("stop",profile);}
    }
}
