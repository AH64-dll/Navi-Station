// Navi Setup: choose parts, install, link, repair and remove. The work is done by installer.py.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Shapes;
using Path=System.IO.Path;

class Setup {
    const string Magic="NAVIPAY1";
    static readonly string Self=System.Reflection.Assembly.GetExecutingAssembly().Location;
    static readonly string Root=Path.Combine(Ui.LocalData(),"Programs","Navi Station");
    static readonly string Shots=Environment.GetEnvironmentVariable("NAVI_SETUP_SHOTS");

    readonly Window window=Ui.Load("Setup.xaml");
    readonly string work=Path.Combine(Path.GetTempPath(),"navi-setup-"+Guid.NewGuid().ToString("N"));
    string engine, source, sealedHash, page="choose", copyTo;
    Dictionary<string,object> report=new Dictionary<string,object>();
    bool busy, uninstalled;

    T Get<T>(string name) where T:class{return (T)window.FindName(name);}
    bool On(string name){return Get<ToggleButton>(name).IsChecked==true;}
    static bool Flag(Dictionary<string,object> data,string name){object v;return data.TryGetValue(name,out v) && v is bool && (bool)v;}
    static string Str(Dictionary<string,object> data,string name){object v;return data.TryGetValue(name,out v)?v as string:null;}

    // ---- Package. A full setup file carries a ZIP after the program; the installed copy does not.
    static long PayloadStart(out string hash){
        hash=null;
        using(var file=File.OpenRead(Self)){
            if(file.Length<80)return 0;
            file.Seek(-80,SeekOrigin.End);
            var foot=new byte[80];
            for(int n=0;n<80;)n+=file.Read(foot,n,80-n);
            if(Encoding.ASCII.GetString(foot,72,8)!=Magic)return 0;
            hash=Encoding.ASCII.GetString(foot,0,64);
            return file.Length-80-BitConverter.ToInt64(foot,64);
        }
    }
    class Part:Stream {
        readonly Stream file;readonly long start,size;long at;
        public Part(Stream f,long s,long n){file=f;start=s;size=n;}
        public override int Read(byte[] b,int o,int c){
            if(at>=size)return 0;
            file.Position=start+at;
            int n=file.Read(b,o,(int)Math.Min(c,size-at));at+=n;return n;
        }
        public override long Seek(long o,SeekOrigin w){at=w==SeekOrigin.Begin?o:w==SeekOrigin.Current?at+o:size+o;return at;}
        public override bool CanRead{get{return true;}} public override bool CanSeek{get{return true;}} public override bool CanWrite{get{return false;}}
        public override long Length{get{return size;}} public override long Position{get{return at;}set{at=value;}}
        public override void Flush(){} public override void SetLength(long v){throw new NotSupportedException();}
        public override void Write(byte[] b,int o,int c){throw new NotSupportedException();}
    }
    static bool HasPackage(){string h;return PayloadStart(out h)>0;}
    static string ActiveBuild(){
        string state=Path.Combine(Root,"installed.json");
        if(!File.Exists(state))return null;
        string key=Str(Ui.Json(File.ReadAllText(state)),"active");
        return key==null?null:Path.Combine(Root,key);
    }
    void Prepare(Action<double> progress){
        if(engine!=null)return;
        string target=Path.Combine(work,"package"), hash;
        long start=PayloadStart(out hash);
        Directory.CreateDirectory(target);
        if(start>0){
            using(var file=File.OpenRead(Self))
            using(var zip=new ZipArchive(new Part(file,0,file.Length-80),ZipArchiveMode.Read)){
                long total=Math.Max(1,zip.Entries.Sum(e=>e.Length)),done=0;
                foreach(var entry in zip.Entries){
                    string path=Path.GetFullPath(Path.Combine(target,entry.FullName));
                    if(!path.StartsWith(target+"\\",StringComparison.OrdinalIgnoreCase))throw new IOException("Damaged setup file");
                    if(entry.FullName.EndsWith("/"))continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    entry.ExtractToFile(path);
                    done+=entry.Length;progress((double)done/total);
                }
            }
            source=target;sealedHash=hash;
        }else{
            // Work from a copy, so the installed files can be replaced or removed.
            string build=ActiveBuild();
            if(build==null)throw new IOException("This copy of Navi Setup only manages an existing installation. Open the setup file you downloaded.");
            foreach(string file in Directory.GetFiles(Path.Combine(build,"python"),"*",SearchOption.AllDirectories)){
                string path=Path.Combine(target,file.Substring(build.Length+1));
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.Copy(file,path);
            }
            File.Copy(Path.Combine(build,"installer.py"),Path.Combine(target,"installer.py"));
            source=build;sealedHash=null;
        }
        engine=target;
    }
    Dictionary<string,object> Run(IEnumerable<string> args,Action<Dictionary<string,object>> line){
        var info=new ProcessStartInfo(Path.Combine(engine,@"python\python.exe"),
            "-I -B "+string.Join(" ",new[]{Path.Combine(engine,"installer.py")}.Concat(args).Select(Ui.Quote))){
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
        info.EnvironmentVariables["PYTHONUTF8"]="1";
        Dictionary<string,object> last=null;
        using(var child=Process.Start(info)){
            var errors=child.StandardError.ReadToEndAsync();
            string text;
            while((text=child.StandardOutput.ReadLine())!=null){
                if(!text.StartsWith("{"))continue;
                last=Ui.Json(text);
                if(line!=null)line(last);
            }
            child.WaitForExit();
            if(child.ExitCode!=0){
                // A Python traceback ends with the useful line.
                string error=errors.Result.Trim();
                throw new IOException(error.StartsWith("Traceback")?error.Substring(error.LastIndexOf('\n')+1):Ui.FirstLine(error));
            }
        }
        return last;
    }

    // ---- Pages
    void Show(string next){
        page=next;
        foreach(string name in new[]{"Choose","Options","Work","Done"})
            Get<UIElement>("Page"+name).Visibility=name.ToLowerInvariant()==next?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("Back").Visibility=next=="options"?Visibility.Visible:Visibility.Hidden;
        Get<Button>("Cancel").Visibility=next=="done" || next=="work"?Visibility.Collapsed:Visibility.Visible;
        var button=Get<Button>("Next");
        button.Visibility=next=="work"?Visibility.Collapsed:Visibility.Visible;
        bool installed=Flag(report,"installed");
        button.Content=next=="choose"?"Next":next=="options"?(installed?"Apply":"Install"):"Finish";
        Refresh();
    }
    List<string> Chosen(){
        if(On("Bundle"))return new List<string>{"console","vm","os"};
        var list=new List<string>();
        if(On("PartConsole"))list.Add("console");
        if(On("PartVm"))list.Add("vm");
        if(On("PartOs"))list.Add("os");
        return list;
    }
    static HashSet<string> Installed(Dictionary<string,object> data){
        object list;
        return new HashSet<string>(data.TryGetValue("parts",out list)?((ArrayList)list).Cast<string>():new string[0]);
    }
    bool refreshing;
    void Refresh(){
        if(refreshing)return;
        refreshing=true;
        bool all=On("Bundle");
        foreach(string part in new[]{"PartConsole","PartVm","PartOs"}){
            var box=Get<CheckBox>(part);
            if(all)box.IsChecked=true;
            box.IsHitTestVisible=box.Focusable=!all;
            box.Opacity=all?0.85:1;
        }
        var chosen=Chosen();
        refreshing=false;
        Light(chosen.Contains("console"),chosen.Contains("vm"),chosen.Contains("os"));
        bool missing=!HasPackage() && chosen.Any(p=>p!="os" && !Installed(report).Contains(p));
        Get<TextBlock>("ChooseNote").Text=chosen.Count==0?"Choose at least one part.":
            missing?"To add a part, open the Navi Setup file you downloaded.":"";
        if(page=="choose")Get<Button>("Next").IsEnabled=chosen.Count>0 && !missing;
        else Get<Button>("Next").IsEnabled=true;
        Get<UIElement>("OsBox").Visibility=chosen.Contains("os")?Visibility.Visible:Visibility.Collapsed;
        Get<UIElement>("LinkStartup").Visibility=chosen.Contains("console")?Visibility.Visible:Visibility.Collapsed;
        Get<UIElement>("CopyBox").Visibility=On("Copy")?Visibility.Visible:Visibility.Collapsed;
        Get<TextBlock>("CopyText").Text=copyTo??"No folder chosen";
        long free=0;
        try{free=new DriveInfo(Path.GetPathRoot(Root)).AvailableFreeSpace;}catch(ArgumentException){}
        long need=(chosen.Contains("console")?200L:60L)+(chosen.Contains("vm")?340L:0L);
        Get<TextBlock>("Space").Text="Navi goes in "+Root+" for your account only. It uses about "+need+" MB, and "+(free>>30)+" GB is free on that drive.";
    }
    void Light(bool console,bool vm,bool os){
        Get<Ellipse>("NodeConsole").Opacity=console?1:0.22;
        Get<Ellipse>("NodeVm").Opacity=vm?1:0.22;
        Get<Ellipse>("NodeOs").Opacity=os?1:0.22;
        Get<Line>("WireVm").Opacity=console && vm?0.95:0.12;
        Get<Line>("WireOs").Opacity=vm && os?0.95:0.12;
        Get<Line>("WireAgent").Opacity=console && vm && os?0.95:0.12;
        Get<TextBlock>("LinkText").Text=console && vm && os?"Your agents can use Navi OS through Navi VM. Setup links all three.":
            console && vm?"Your agents can run small jobs in Navi VM. Add Navi OS for a full Linux system.":
            vm && os?"Navi OS runs in its own window. Add Navi Console to use it with agents.":
            console?"Navi Console works alone. Add Navi VM to give agents a safe place to run things.":
            vm?"Navi VM runs small scripts. Add Navi OS for a full Linux system.":"";
    }
    static bool IsDisk(string path){
        try{
            var head=new byte[16];
            using(var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
                if(file.Read(head,0,16)!=16)return false;
            return head[0]=='Q' && head[1]=='F' && head[2]=='I' && head[3]==0xFB && head.Skip(8).Take(8).All(b=>b==0);
        }catch(IOException){return false;}catch(UnauthorizedAccessException){return false;}
    }
    void FindDisks(){
        var list=Get<ListBox>("Images");
        var found=new List<string>();
        Action<string> add=path=>{if(path!=null && File.Exists(path) && !found.Contains(path,StringComparer.OrdinalIgnoreCase) && IsDisk(path))found.Add(path);};
        string link=Path.Combine(Ui.VmRoot(),"navi-os.json");
        try{if(File.Exists(link))add(Str(Ui.Json(File.ReadAllText(link)),"image"));}catch(Exception){/* A damaged link is replaced below. */}
        add(Path.Combine(Ui.VmRoot(),"navi-os-base.qcow2"));
        string home=Environment.GetEnvironmentVariable("USERPROFILE")??"";
        var folders=new List<string>{Path.GetDirectoryName(Self),Path.Combine(home,"Downloads"),Path.Combine(home,"Navi OS")};
        foreach(var drive in DriveInfo.GetDrives())if(drive.DriveType==DriveType.Fixed && drive.IsReady)folders.Add(Path.Combine(drive.Name,"Navi OS"));
        foreach(string folder in folders)try{
            if(Directory.Exists(folder))foreach(string file in Directory.GetFiles(folder,"navi-os*.qcow2"))add(file);
        }catch(IOException){}catch(UnauthorizedAccessException){}
        foreach(string path in found)AddDisk(path);
        if(list.Items.Count>0)list.SelectedIndex=0;
        DiskText();
    }
    void AddDisk(string path){
        var row=new StackPanel{Tag=path};
        row.Children.Add(new TextBlock{Text=Path.GetFileName(path)+"  ("+(new FileInfo(path).Length/1073741824.0).ToString("0.0")+" GB)",FontWeight=FontWeights.SemiBold});
        row.Children.Add(new TextBlock{Text=Path.GetDirectoryName(path),Foreground=Ui.Brush("Soft"),TextTrimming=TextTrimming.CharacterEllipsis,TextWrapping=TextWrapping.NoWrap});
        Get<ListBox>("Images").Items.Add(row);
    }
    void DiskText(){
        bool any=Get<ListBox>("Images").Items.Count>0;
        Get<UIElement>("Images").Visibility=any?Visibility.Visible:Visibility.Collapsed;
        Get<TextBlock>("OsText").Text=any?"Setup found this disk and will link it to Navi VM. Keep the file in its folder afterwards, or copy it somewhere else below.":
            "Setup did not find a Navi OS disk (a file named navi-os…qcow2). Choose it below, or continue and link it later from Navi Setup.";
        Get<UIElement>("Copy").Visibility=any?Visibility.Visible:Visibility.Collapsed;
    }
    string Disk(){
        var row=Get<ListBox>("Images").SelectedItem as StackPanel;
        return row==null?null:(string)row.Tag;
    }
    void Results(string title,string text){
        Get<TextBlock>("DoneTitle").Text=title;
        Get<TextBlock>("DoneText").Text=text;
        var rows=Get<StackPanel>("Rows");
        rows.Children.Clear();
        object list;
        if(report.TryGetValue("rows",out list))foreach(Dictionary<string,object> row in (ArrayList)list){
            bool ok=Flag(row,"ok");
            var line=new DockPanel{Margin=new Thickness(0,0,0,8),LastChildFill=true};
            var mark=new TextBlock{Text=ok?"\u2713":"!",Width=24,FontSize=16,FontWeight=FontWeights.Bold,Foreground=Ui.Brush(ok?"Good":"Warn")};
            DockPanel.SetDock(mark,Dock.Left);line.Children.Add(mark);
            string fix=Str(row,"fix");
            if(fix!=null){
                var button=new Button{Content=fix=="hypervisor"?"Turn on\u2026":fix=="webview"?"Get it\u2026":fix=="os"?"Link a disk\u2026":"Repair",VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(8,0,0,0)};
                button.Click+=delegate{Fix(fix);};
                DockPanel.SetDock(button,Dock.Right);line.Children.Add(button);
            }
            var body=new StackPanel();
            body.Children.Add(new TextBlock{Text=Str(row,"name"),FontWeight=FontWeights.SemiBold});
            body.Children.Add(new TextBlock{Text=Str(row,"text"),Foreground=Ui.Brush("Soft")});
            line.Children.Add(body);rows.Children.Add(line);
        }
        var parts=Installed(report);
        if(!uninstalled && Flag(report,"installed")){
            var bar=new WrapPanel{Margin=new Thickness(0,8,0,0)};
            foreach(string part in new[]{"console","vm"})if(parts.Contains(part)){
                string name=part;
                var open=new Button{Content=part=="console"?"Open Navi Console":"Open Navi VM",Margin=new Thickness(0,0,8,0)};
                open.Click+=delegate{Start(Path.Combine(Root,"Navi Launcher.exe"),name,false);};
                bar.Children.Add(open);
            }
            rows.Children.Add(bar);
            Light(parts.Contains("console"),parts.Contains("vm"),parts.Contains("os"));
        }
        Show("done");
        if(!uninstalled)Light(parts.Contains("console"),parts.Contains("vm"),parts.Contains("os"));
    }
    bool Start(string file,string args,bool admin){
        try{Process.Start(new ProcessStartInfo(file,args){UseShellExecute=true,Verb=admin?"runas":""});return true;}
        catch(System.ComponentModel.Win32Exception e){
            if(e.NativeErrorCode!=1223)MessageBox.Show(window,e.Message,"Navi Setup");
            return false;
        }
    }
    void Fix(string fix){
        if(fix=="webview")Start("https://developer.microsoft.com/microsoft-edge/webview2/","",false);
        else if(fix=="repair")Repair();
        else if(fix=="os"){
            SetParts(Installed(report).Concat(new[]{"os"}));
            Show("options");
        }else if(MessageBox.Show(window,"Navi VM needs a Windows feature called Windows Hypervisor Platform. Turn it on now? Windows asks for administrator approval, and you need to restart afterwards.",
            "Navi Setup",MessageBoxButton.YesNo,MessageBoxImage.Question)==MessageBoxResult.Yes)
            Start(Path.Combine(Environment.SystemDirectory,"dism.exe"),"/Online /Enable-Feature /FeatureName:HypervisorPlatform /All /NoRestart",true);
    }
    void SetParts(IEnumerable<string> parts){
        var set=new HashSet<string>(parts);
        bool all=set.Count==0 || (set.Contains("console") && set.Contains("vm") && set.Contains("os"));
        Get<RadioButton>(all?"Bundle":"Custom").IsChecked=true;
        if(!all){
            Get<CheckBox>("PartConsole").IsChecked=set.Contains("console");
            Get<CheckBox>("PartVm").IsChecked=set.Contains("vm") || set.Contains("os");
            Get<CheckBox>("PartOs").IsChecked=set.Contains("os");
        }
        Refresh();
    }

    // ---- Work
    async Task<bool> Work(string title,Func<Dictionary<string,object>> action){
        busy=true;
        Get<TextBlock>("WorkTitle").Text=title;
        Say("Getting ready",0);
        Show("work");
        string error=null;
        try{
            var result=await Task.Run(()=>{Prepare(p=>Say("Unpacking",p*0.3));return action();});
            object value;
            if(result!=null)report=result.TryGetValue("report",out value)?(Dictionary<string,object>)value:result;
        }catch(Exception e){error=e.Message;}
        busy=false;
        if(error==null)return true;
        uninstalled=true; // Hides the buttons that need an installation.
        Results("Setup stopped",error+"\n\nYour earlier installation and files are still there.");
        uninstalled=false;
        Get<Button>("Back").Visibility=Visibility.Visible;
        return false;
    }
    void Say(string text,double value){
        window.Dispatcher.BeginInvoke((Action)delegate{
            if(text!=null)Get<TextBlock>("WorkText").Text=text;
            Get<ProgressBar>("Bar").Value=value;
        });
    }
    void Progress(Dictionary<string,object> line){
        object value;
        if(line.TryGetValue("progress",out value))Say(Str(line,"text"),0.3+0.7*Convert.ToDouble(value));
    }
    string Stub(){
        // Keep only the program part beside the installation, without the package.
        string hash,path=Path.Combine(work,"Navi Setup.exe");
        long size=PayloadStart(out hash);
        using(var from=File.OpenRead(Self))using(var to=File.Create(path)){
            if(size==0)size=from.Length;
            var block=new byte[1048576];
            while(size>0){int n=from.Read(block,0,(int)Math.Min(block.Length,size));if(n==0)break;to.Write(block,0,n);size-=n;}
        }
        return path;
    }
    List<string> Request(bool repair){
        var args=new List<string>{"setup","--source",source,"--setup",Stub()};
        if(sealedHash!=null)args.AddRange(new[]{"--sha256",sealedHash});
        if(repair)args.Add("--repair");
        return args;
    }
    async Task Install(){
        var chosen=Chosen();
        string disk=chosen.Contains("os")?Disk():null, folder=On("Copy")?copyTo:null;
        if(On("Copy") && folder==null && disk!=null){MessageBox.Show(window,"Choose a folder for the copy.","Navi Setup");return;}
        var links=new List<string>();
        if(On("LinkMenu"))links.Add("shortcut");
        if(On("LinkDesktop"))links.Add("desktop");
        if(On("LinkStartup") && chosen.Contains("console"))links.Add("startup");
        bool before=Flag(report,"installed");
        if(!await Work(before?"Updating Navi":"Installing Navi",()=>{
            var args=Request(false);
            args.AddRange(new[]{"--parts",string.Join(",",chosen),"--links",string.Join(",",links)});
            if(disk!=null)args.AddRange(new[]{"--image",disk});
            if(disk!=null && folder!=null)args.AddRange(new[]{"--copy-to",folder});
            return Run(args,Progress);
        }))return;
        var rows=((ArrayList)report["rows"]).Cast<Dictionary<string,object>>();
        bool good=rows.All(r=>Flag(r,"ok"));
        Results(good?"Navi is ready":"Almost ready",good?(Installed(report).Count>1?"Everything you chose is installed and linked.":"Installed.")
            :"Navi is installed. One or more items below still need you.");
    }
    async void Repair(){
        if(!HasPackage()){MessageBox.Show(window,"Repair needs the Navi Setup file you downloaded. Open that file and choose Repair.","Navi Setup");return;}
        if(await Work("Repairing Navi",()=>Run(Request(true),Progress)))Results("Navi is repaired","Every file was replaced with a fresh copy.");
    }
    async void CheckLinks(){
        if(await Work("Checking the links",()=>Run(new[]{"report"},null)))Results("How the parts are linked","");
    }
    async void Uninstall(){
        if(MessageBox.Show(window,"Remove Navi from this PC? Your projects, settings, Navi OS disk and saved Navi OS changes stay where they are.","Navi Setup",
            MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
        await RemoveAll();
    }
    async Task RemoveAll(){
        if(await Work("Removing Navi",()=>Run(new[]{"uninstall","--confirm"},null))){
            object kept;
            int count=report.TryGetValue("retained",out kept)?((ArrayList)kept).Count:0;
            uninstalled=true;
            report=new Dictionary<string,object>();
            Light(false,false,false);
            Results("Navi is removed","Your projects, settings and Navi OS disk are still on this PC."+(count>0?" "+count+" changed or added files were left in "+Root+".":""));
        }
    }

    Setup(bool remove){
        window.Closing+=(o,e)=>{if(busy){e.Cancel=true;MessageBox.Show(window,"Setup is still working. It takes about a minute.","Navi Setup");}};
        window.Closed+=delegate{Clean();};
        foreach(string name in new[]{"Bundle","Custom","PartConsole","PartVm","PartOs","Copy"}){
            string changed=name;
            RoutedEventHandler update=delegate{
                if(!refreshing && !On("Bundle")){
                    // Navi OS needs Navi VM, whichever of the two was clicked.
                    refreshing=true;
                    if(changed=="PartOs" && On("PartOs"))Get<CheckBox>("PartVm").IsChecked=true;
                    if(changed=="PartVm" && !On("PartVm"))Get<CheckBox>("PartOs").IsChecked=false;
                    refreshing=false;
                }
                Refresh();
            };
            Get<ToggleButton>(name).Checked+=update;
            Get<ToggleButton>(name).Unchecked+=update;
        }
        Get<Button>("Browse").Click+=delegate{
            var dialog=new Microsoft.Win32.OpenFileDialog{Title="Choose a Navi OS disk",Filter="Navi OS disk (*.qcow2)|*.qcow2"};
            if(dialog.ShowDialog(window)!=true)return;
            if(!IsDisk(dialog.FileName)){MessageBox.Show(window,"That file is not a complete Navi OS disk.","Navi Setup");return;}
            AddDisk(dialog.FileName);
            Get<ListBox>("Images").SelectedIndex=Get<ListBox>("Images").Items.Count-1;
            DiskText();
        };
        Get<Button>("CopyBrowse").Click+=delegate{
            using(var dialog=new System.Windows.Forms.FolderBrowserDialog{Description="Folder for the Navi OS disk"})
                if(dialog.ShowDialog()==System.Windows.Forms.DialogResult.OK)copyTo=dialog.SelectedPath;
            Refresh();
        };
        Get<Button>("Back").Click+=delegate{Show(page=="done"?"options":"choose");};
        Get<Button>("Cancel").Click+=delegate{window.Close();};
        Get<Button>("Next").Click+=async delegate{
            if(page=="choose")Show("options");
            else if(page=="options")await Install();
            else window.Close();
        };
        Get<Button>("Check").Click+=delegate{CheckLinks();};
        Get<Button>("Repair").Click+=delegate{Repair();};
        Get<Button>("Remove").Click+=delegate{Uninstall();};
        Existing();
        FindDisks();
        Show("choose");
        if(remove)window.ContentRendered+=delegate{Uninstall();};
        if(Shots!=null)window.ContentRendered+=async delegate{await Tour();};
    }
    void Existing(){
        string state=Path.Combine(Root,"installed.json");
        if(!File.Exists(state))return;
        try{
            var data=Ui.Json(File.ReadAllText(state));
            string key=Str(data,"active");
            var meta=(Dictionary<string,object>)((Dictionary<string,object>)data["versions"])[key];
            var parts=((ArrayList)meta["parts"]).Cast<string>().ToList();
            if(File.Exists(Path.Combine(Ui.VmRoot(),"navi-os.json")))parts.Add("os");
            report=new Dictionary<string,object>{{"installed",true},{"parts",new ArrayList(parts)}};
            foreach(var pair in new Dictionary<string,string>{{"shortcut","LinkMenu"},{"desktop","LinkDesktop"},{"startup","LinkStartup"}}){
                object on;
                Get<CheckBox>(pair.Value).IsChecked=data.TryGetValue(pair.Key,out on) && on is ArrayList && ((ArrayList)on).Count>0;
            }
            Get<TextBlock>("ChooseTitle").Text="Navi is installed";
            Get<TextBlock>("ChooseText").Text="Add or remove parts, link Navi OS, or check that everything works together.";
            Get<UIElement>("ManageBar").Visibility=Visibility.Visible;
            SetParts(parts);
        }catch(Exception e){Get<TextBlock>("ChooseText").Text="The current installation could not be read: "+e.Message;}
    }
    void Clean(){
        try{if(Directory.Exists(work))Directory.Delete(work,true);}catch(IOException){}catch(UnauthorizedAccessException){}
    }
    // Automated check: walks through setup in private folders and saves a picture of each page.
    async Task Tour(){
        int code=1;
        try{
            Directory.CreateDirectory(Shots);
            Func<string,Task> shot=async name=>{await Task.Delay(250);Ui.Shot(window,Path.Combine(Shots,name+".png"));};
            string plan=Environment.GetEnvironmentVariable("NAVI_SETUP_PLAN")??"look";
            await shot(plan+"-1-choose");
            if(plan=="uninstall"){await RemoveAll();await shot(plan+"-2-done");}
            else if(plan=="look"){
                SetParts(new[]{"console"});await shot("look-2-console");
                SetParts(new[]{"vm","os"});await shot("look-3-vm-os");
                SetParts(new string[0]);Show("options");await shot("look-4-options");
            }else if(plan=="repair"){Repair();while(busy)await Task.Delay(200);await shot(plan+"-2-done");}
            else{
                SetParts(plan.Split('+'));
                await shot(plan+"-2-parts");
                Show("options");await shot(plan+"-3-options");
                var work=Install();
                await Task.Delay(1500);
                if(busy)await shot(plan+"-4-working");
                await work;
                await shot(plan+"-5-done");
            }
            File.WriteAllText(Path.Combine(Shots,plan+".json"),new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(
                new{title=Get<TextBlock>("DoneTitle").Text,text=Get<TextBlock>("DoneText").Text,report=report}));
            code=0;
        }catch(Exception e){File.WriteAllText(Path.Combine(Shots,"error.txt"),e.ToString());}
        window.Close();
        Environment.ExitCode=code;
    }

    [STAThread] static void Main(string[] args){
        bool remove=args.Contains("--uninstall");
        if(Self.StartsWith(Root+"\\",StringComparison.OrdinalIgnoreCase)){
            // Windows locks a running program, so the installed copy runs from the temporary folder.
            string folder=Path.Combine(Path.GetTempPath(),"navi-setup-run-"+Guid.NewGuid().ToString("N")), copy=Path.Combine(folder,"Navi Setup.exe");
            Directory.CreateDirectory(folder);
            File.Copy(Self,copy);
            Process.Start(new ProcessStartInfo(copy,string.Join(" ",args.Select(Ui.Quote))){UseShellExecute=false,WorkingDirectory=Environment.SystemDirectory}).Dispose();
            return;
        }
        var app=new Application();
        app.DispatcherUnhandledException+=(o,e)=>{e.Handled=true;MessageBox.Show(e.Exception.Message,"Navi Setup");};
        var setup=new Setup(remove);
        if(Shots!=null){setup.window.WindowStartupLocation=WindowStartupLocation.Manual;setup.window.Left=-4000;setup.window.Top=0;setup.window.ShowInTaskbar=false;setup.window.ShowActivated=false;}
        app.Run(setup.window);
        // Remove the temporary copy made above once this process has ended.
        string own=Path.GetDirectoryName(Self);
        if(Path.GetFileName(own).StartsWith("navi-setup-run-") && string.Equals(Path.GetDirectoryName(own),Path.GetTempPath().TrimEnd('\\'),StringComparison.OrdinalIgnoreCase))
            Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"cmd.exe"),
                "/d /c ping -n 3 127.0.0.1 >nul & del \""+Self+"\" & rd \""+own+"\""){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Environment.SystemDirectory});
    }
}
