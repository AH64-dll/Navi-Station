// Shared by Navi Setup and the Navi VM window. Built with the C# 5 compiler in Windows.
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;

static class Ui {
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window,int attribute,ref int value,int size);

    public static string Text(string name){
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        using(var reader=new StreamReader(stream,Encoding.UTF8))return reader.ReadToEnd();
    }
    public static Window Load(string name){
        // Styles must exist while the window is parsed, so register them first.
        Application.Current.Resources.MergedDictionaries.Add((ResourceDictionary)XamlReader.Parse(Text("Theme.xaml")));
        var window=(Window)XamlReader.Parse(Text(name).Replace("{StaticResource","{DynamicResource"));
        using(var icon=Assembly.GetExecutingAssembly().GetManifestResourceStream("navi.ico"))
            if(icon!=null)window.Icon=BitmapFrame.Create(icon,BitmapCreateOptions.None,BitmapCacheOption.OnLoad);
        window.SourceInitialized+=delegate{
            int on=1,caption=0x5F3A1C;
            var handle=new WindowInteropHelper(window).Handle;
            DwmSetWindowAttribute(handle,20,ref on,4);
            DwmSetWindowAttribute(handle,35,ref caption,4);
        };
        return window;
    }
    public static Brush Brush(string key){return (Brush)Application.Current.Resources[key];}
    public static Dictionary<string,object> Json(string text){
        return new JavaScriptSerializer{MaxJsonLength=8388608}.Deserialize<Dictionary<string,object>>(text);
    }
    public static string FirstLine(string text){
        foreach(string line in (text??"").Split('\n'))if(line.Trim().Length>0 && !line.StartsWith("usage:"))return line.Trim();
        return "The operation failed without a message.";
    }
    // Command-line quoting that CommandLineToArgvW reverses exactly.
    public static string Quote(string value){
        var result=new StringBuilder("\"");
        int slashes=0;
        foreach(char c in value){
            if(c=='\\'){slashes++;continue;}
            result.Append('\\',c=='"'?slashes*2+1:slashes);
            slashes=0;
            result.Append(c);
        }
        return result.Append('\\',slashes*2).Append('"').ToString();
    }
    public static string LocalData(){
        return Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    }
    public static string VmRoot(){
        return Environment.GetEnvironmentVariable("NAVI_VM_ROOT") ?? Path.Combine(LocalData(),"Navi","t3");
    }
    public static void Shot(Window window,string path){
        window.UpdateLayout();
        var image=new RenderTargetBitmap((int)window.ActualWidth,(int)window.ActualHeight,96,96,PixelFormats.Pbgra32);
        image.Render(window);
        var encoder=new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(image));
        using(var file=File.Create(path))encoder.Save(file);
    }
}
