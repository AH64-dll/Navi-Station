using System;
using System.IO;
using System.Text.RegularExpressions;
using System.Speech.Synthesis;
using System.Speech.Recognition;
using System.Windows.Forms;
using System.Threading.Tasks;

partial class Station {
    SpeechRecognitionEngine recognizer;
    SpeechSynthesizer speaker;
    Timer captureLimit;
    bool cancelled;
    static string Spoken(string text) {
        text=text.Substring(0,Math.Min(text.Length,4096));
        text=Regex.Replace(text,@"(?s)"+new string((char)96,3)+".*?("+new string((char)96,3)+"|$)"," ");
        text=Regex.Replace(text,@"https?://\S+|[\x60#*_~]"," ");
        return text.Substring(0,Math.Min(text.Length,600)).Trim();
    }
    void HaltVoice(){
        cancelled=true;
        if(captureLimit!=null)captureLimit.Stop();
        if(recognizer!=null)recognizer.RecognizeAsyncCancel();
        if(speaker!=null)speaker.SpeakAsyncCancelAll();
    }
    void ReleaseVoice(){
        HaltVoice();
        if(captureLimit!=null){captureLimit.Dispose();captureLimit=null;}
        if(recognizer!=null){recognizer.Dispose();recognizer=null;}
        if(speaker!=null){speaker.Dispose();speaker=null;}
    }
    string SpeechCommand(string op,string text){
        if(op=="windows_speech_cancel"){HaltVoice();return "{}";}
        if(op=="windows_speech_finish"){
            if(recognizer!=null)recognizer.RecognizeAsyncStop();
            return "{}";
        }
        if(!Visible || !ContainsFocus || Test)throw new IOException("Activate the personal Station window first.");
        if(op=="windows_speak"){
            if(recognizer!=null)return "{}";
            var line=Spoken(text);
            if(line.Length>0){
                if(speaker==null)speaker=new SpeechSynthesizer();
                speaker.SpeakAsyncCancelAll();
                speaker.SetOutputToDefaultAudioDevice();
                speaker.SpeakAsync(line);
            }
            return "{}";
        }
        if(op!="windows_dictate" || recognizer!=null)throw new IOException("Dictation is busy.");
        if(MessageBox.Show(this,"Use the default Windows microphone for one phrase, up to 20 seconds? Recognition runs locally. Review the draft before sending.","Navi dictation",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)
            return Json().Serialize(new {ok=true,result=new {listening=false}});
        if(speaker!=null)speaker.SpeakAsyncCancelAll();
        var engine=new SpeechRecognitionEngine();
        int page=revision;
        try{
            engine.LoadGrammar(new DictationGrammar());
            engine.InitialSilenceTimeout=TimeSpan.FromSeconds(8);
            engine.SetInputToDefaultAudioDevice();
            engine.RecognizeCompleted+=(sender,args)=>{
                if(IsDisposed || engine!=recognizer)return;
                BeginInvoke(new Action(()=>{
                    if(recognizer!=engine)return;
                    bool discard=cancelled || args.Cancelled || args.Error!=null;
                    string result=discard || args.Result==null?"":args.Result.Text;
                    captureLimit.Stop();
                    recognizer=null;
                    engine.Dispose();
                    if(!IsDisposed && page==revision && browser.CoreWebView2.Source==Page){
                        browser.CoreWebView2.PostWebMessageAsJson(Json().Serialize(new {type="dictation",text=result,cancelled=discard}));
                    }
                }));
            };
            cancelled=false;
            recognizer=engine;
            if(captureLimit==null){
                captureLimit=new Timer{Interval=20000};
                captureLimit.Tick+=delegate{captureLimit.Stop();if(recognizer!=null)recognizer.RecognizeAsyncStop();};
            }
            engine.RecognizeAsync(RecognizeMode.Single);
            captureLimit.Start();
            return Json().Serialize(new {ok=true,result=new {listening=true}});
        }catch{recognizer=null;engine.Dispose();throw;}
    }
    static void SpeechTest(){
        using(var voice=new SpeechSynthesizer())
        using(var audio=new MemoryStream())
        using(var input=new SpeechRecognitionEngine()){
            voice.SetOutputToWaveStream(audio);
            voice.Speak(Spoken("Test Navi voice"));
            voice.SetOutputToNull();
            if(audio.Length<1024)throw new IOException("No speech generated.");
            audio.Position=0;
            input.LoadGrammar(new Grammar(new GrammarBuilder("Test Navi voice")));
            input.SetInputToWaveStream(audio);
            var result=input.Recognize(TimeSpan.FromSeconds(8));
            if(result==null || !String.Equals(result.Text,"Test Navi voice",StringComparison.OrdinalIgnoreCase))
                throw new IOException("Local speech round trip failed.");
            input.UnloadAllGrammars();
            input.LoadGrammar(new DictationGrammar());
        }
    }
}
