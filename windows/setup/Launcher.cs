// Opens the active, unchanged Navi build. Shortcuts point here so they survive updates.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

static class Launcher {
    static string Hash(string path){
        using(var sha=SHA256.Create())using(var file=File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-","").ToLowerInvariant();
    }
    static Dictionary<string,object> Read(string path){
        return new JavaScriptSerializer{MaxJsonLength=33554432}.Deserialize<Dictionary<string,object>>(File.ReadAllText(path));
    }
    [STAThread] static int Main(string[] args){
        try{
            string root=AppDomain.CurrentDomain.BaseDirectory;
            var state=Read(Path.Combine(root,"installed.json"));
            string key=state["active"] as string;
            if(key==null || !Regex.IsMatch(key,"^build-[0-9a-f]{32}$"))throw new IOException("Navi is not installed correctly.");
            string build=Path.Combine(root,key), manifest=Path.Combine(build,"navi-package.json");
            var meta=(Dictionary<string,object>)((Dictionary<string,object>)state["versions"])[key];
            if(Hash(manifest)!=(string)meta["sha256"])throw new IOException("Navi's file list has changed.");
            string name=args.Length>0 && args[0]=="vm"?"NaviVM.exe":"Navi.exe";
            var files=(Dictionary<string,object>)Read(manifest)["files"];
            // Check the program and what it loads first. Navi Setup checks every file.
            foreach(string item in new[]{name,"navid.exe","navi-vm.exe","bridge.js","WebView2Loader.dll","Microsoft.Web.WebView2.Core.dll","Microsoft.Web.WebView2.WinForms.dll"}){
                object entry;
                if(!files.TryGetValue(item,out entry)){
                    if(item==name)throw new IOException("This part of Navi is not installed.");
                    continue;
                }
                if(Hash(Path.Combine(build,item))!=(string)((System.Collections.ArrayList)entry)[1])throw new IOException(item+" has changed.");
            }
            Process.Start(new ProcessStartInfo(Path.Combine(build,name)){WorkingDirectory=build,UseShellExecute=false}).Dispose();
            return 0;
        }catch(Exception e){
            if(Environment.GetEnvironmentVariable("NAVI_HOST_TEST")=="1")Console.Error.WriteLine(e.Message);
            else MessageBox.Show(e.Message+"\n\nOpen Navi Setup from the Start menu and choose Repair.","Navi",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
