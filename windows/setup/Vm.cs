// The Navi VM window, for using the virtual machine without Navi Console.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

class VmWindow {
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    readonly Window window=Ui.Load("Vm.xaml");
    bool linked, busy, open, shared;
    T Get<T>(string name) where T:class{return (T)window.FindName(name);}

    static string Run(string file,string args,string input){
        var info=new ProcessStartInfo(Path.Combine(Root,file),args){WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
        info.EnvironmentVariables["PYTHONUTF8"]="1";
        using(var child=Process.Start(info)){
            var output=child.StandardOutput.ReadToEndAsync();
            var errors=child.StandardError.ReadToEndAsync();
            if(input!=null){var raw=new UTF8Encoding(false).GetBytes(input);child.StandardInput.BaseStream.Write(raw,0,raw.Length);}
            child.StandardInput.Close();
            child.WaitForExit();
            if(child.ExitCode!=0)throw new IOException(Ui.FirstLine(errors.Result));
            return output.Result;
        }
    }
    static Dictionary<string,object> Vm(string args,string input=null){return Ui.Json(Run("navi-vm.exe",args,input));}

    void Buttons(){
        bool pending=!shared && File.Exists(Path.Combine(Ui.VmRoot(),"console","pending.qcow2"));
        foreach(string name in new[]{"Keep","Temp","Bash"})Get<Button>(name).IsEnabled=linked && !busy && !open;
        Get<Button>("Keep").Visibility=pending && !open?Visibility.Collapsed:Visibility.Visible;
        Get<Button>("Recover").Visibility=pending && !open?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("Recover").IsEnabled=linked && !busy;
        Get<Button>("Python").IsEnabled=!busy;
        Get<Button>("Stop").IsEnabled=open || shared;
        Get<Button>("Keep").Content=shared && !open?"Show Navi OS":"Open and keep changes";
        Get<Button>("Link").Visibility=linked?Visibility.Collapsed:Visibility.Visible;
    }
    async Task Refresh(){
        try{
            var d=await Task.Run(()=>Vm("doctor"));
            // Agents can have started the saved system already.
            shared=(string)(await Task.Run(()=>Vm("os state")))["state"]=="running";
            var os=(Dictionary<string,object>)d["navi_os"];
            linked=(bool)os["linked"];
            object error;
            Get<TextBlock>("State").Text=!(bool)d["whpx"]?"Windows Hypervisor Platform is turned off. Open Navi Setup and choose Check links to turn it on.":
                d["cpus"]+" processors, "+(Convert.ToDouble(d["available_mib"])/1024).ToString("0.0")+" GB of memory free";
            Get<TextBlock>("OsText").Text=shared?"Navi OS is running in the background.":linked?(os.TryGetValue("capacity_error",out error)?(string)error:"A full Linux system in its own window. You are signed in automatically."):
                "Navi OS is not linked yet. Link its disk with Navi Setup.";
        }catch(Exception e){Get<TextBlock>("State").Text=e.Message;}
        Buttons();
    }
    async Task Open(string mode){
        open=true;Buttons();
        Get<TextBlock>("OsText").Text="Navi OS is open. To save, type \"sudo poweroff\" in its window or choose Shut down here.";
        string text=null;
        try{
            await Task.Run(()=>Run(File.Exists(Path.Combine(Root,@"python\python.exe"))?@"python\python.exe":"python.exe",@"-I -B t3\t3_browser.py console "+mode+"--confirm",null));
        }catch(Exception e){text=e.Message;}
        open=false;
        await Refresh();
        if(text!=null)Get<TextBlock>("OsText").Text=text;
    }
    async Task Execute(string kind){
        string script=Get<TextBox>("Script").Text.Replace("\r\n","\n");
        if(script.Trim().Length==0)return;
        busy=true;Buttons();
        var output=Get<TextBox>("Output");
        output.Text="Running. This can take up to three minutes.";
        try{
            var result=await Task.Run(()=>{
                string id=(string)Vm("enqueue --kind "+kind,script)["id"];
                try{Vm("dispatch --confirm --task "+id);}
                catch(IOException){
                    // Do not leave a refused script waiting in the queue.
                    if((string)Vm("result --task "+id)["state"]=="queued")Vm("cancel --task "+id);
                    throw;
                }
                return Vm("result --task "+id);
            });
            object code,text;
            output.Text=(result.TryGetValue("exit",out code)?"Exit code "+code+"\n\n":"")+(result.TryGetValue("output",out text)?text:"No output");
        }catch(Exception e){output.Text=e.Message;}
        busy=false;
        await Refresh();
    }
    VmWindow(){
        Get<Button>("Keep").Click+=async delegate{
            if(!shared){await Open("--persistent ");return;}
            try{await Task.Run(()=>Vm("os show"));}
            catch(Exception e){Get<TextBlock>("OsText").Text=e.Message;}
        };
        Get<Button>("Recover").Click+=async delegate{await Open("--persistent --recover ");};
        Get<Button>("Temp").Click+=async delegate{await Open("");};
        Get<Button>("Python").Click+=async delegate{await Execute("python");};
        Get<Button>("Bash").Click+=async delegate{await Execute("shell");};
        Get<Button>("Stop").Click+=async delegate{
            Get<Button>("Stop").IsEnabled=false;
            try{
                await Task.Run(()=>{
                    object id;
                    var state=Vm("status");
                    if(!state.TryGetValue("generation",out id) || !(id is string))throw new IOException("Navi OS is still starting. Try again in a moment.");
                    Vm("stop --confirm --generation "+Guid.ParseExact((string)id,"N").ToString("N"));
                });
            }catch(Exception e){Get<TextBlock>("OsText").Text=e.Message;}
            Buttons();
        };
        Get<Button>("Link").Click+=delegate{
            string setup=Path.Combine(Path.GetDirectoryName(Root.TrimEnd('\\')),"Navi Setup.exe");
            try{Process.Start(new ProcessStartInfo(setup){UseShellExecute=true});}
            catch(Exception){MessageBox.Show(window,"Open the Navi Setup file you downloaded and choose Navi OS.","Navi VM");}
        };
        window.Closing+=(o,e)=>{
            if(!open && !busy)return;
            e.Cancel=true;
            MessageBox.Show(window,open?"Shut down Navi OS before closing this window.":"Wait for the script to finish.","Navi VM");
        };
        window.Activated+=delegate{if(!busy && !open)Buttons();};
        window.ContentRendered+=async delegate{
            await Refresh();
            string shot=Environment.GetEnvironmentVariable("NAVI_VM_SHOT");
            if(shot==null)return;
            string script=Environment.GetEnvironmentVariable("NAVI_VM_SCRIPT");
            if(script!=null){Get<TextBox>("Script").Text=script;await Execute("python");}
            await Task.Delay(200);
            Ui.Shot(window,shot);
            window.Close();
        };
    }
    [STAThread] static void Main(){
        var app=new Application();
        app.DispatcherUnhandledException+=(o,e)=>{e.Handled=true;MessageBox.Show(e.Exception.Message,"Navi VM");};
        var vm=new VmWindow();
        if(Environment.GetEnvironmentVariable("NAVI_VM_SHOT")!=null){vm.window.WindowStartupLocation=WindowStartupLocation.Manual;vm.window.Left=-4000;vm.window.ShowInTaskbar=false;vm.window.ShowActivated=false;}
        app.Run(vm.window);
    }
}
