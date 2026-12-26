/* Synthetic standard retail barcode pixel fixtures; no network or camera. */
"use strict";
const assert=require("node:assert/strict");
const {normalize,makeDecoder}=require("../web_static/barcode_scan.js");
const zxing=require("../web_static/vendor/zxing-library-0.21.3.min.js");
const decode=makeDecoder(zxing);
const L=["0001101","0011001","0010011","0111101","0100011","0110001","0101111","0111011","0110111","0001011"];
const R=L.map(x=>x.replace(/[01]/g,y=>y==="0"?"1":"0"));
const G=R.map(x=>x.split("").reverse().join(""));
const eanParity=["LLLLLL","LLGLGG","LLGGLG","LLGGGL","LGLLGG","LGGLLG","LGGGLL","LGLGLG","LGLGGL","LGGLGL"];

function ean13(code) {
    const parity=eanParity[Number(code[0])];
    return "101"+[...code.slice(1,7)].map((d,i)=>(parity[i]==="L"?L:G)[Number(d)]).join("")+
        "01010"+[...code.slice(7)].map(d=>R[Number(d)]).join("")+"101";
}
function ean8(code) {
    return "101"+[...code.slice(0,4)].map(d=>L[Number(d)]).join("")+"01010"+
        [...code.slice(4)].map(d=>R[Number(d)]).join("")+"101";
}
function image(bits) {
    const padded="0".repeat(12)+bits+"0".repeat(12);
    const w=padded.length*4,h=100;
    const pixel=new Uint8ClampedArray(w*h).fill(255);
    for(let y=8;y<h-8;y++) for(let i=0;i<padded.length;i++) {
        if(padded[i]==="1") pixel.fill(0,y*w+i*4,y*w+i*4+4);
    }
    return [pixel,w,h];
}
assert.equal(normalize("036000291452","gtin"),"036000291452");
assert.equal(normalize("4006381333931","gtin"),"4006381333931");
assert.equal(normalize("96385074","gtin"),"96385074");
assert.equal(normalize("04252614","upce"),"042100005264");
assert.equal(normalize("04252615","upce"),null);
assert.equal(normalize("036000291453","gtin"),null);
for (const [bits,expected] of [
    [ean13("4006381333931"),"4006381333931"],
    [ean13("0036000291452"),"036000291452"],
    [ean8("96385074"),"96385074"],
]) {
    const result=decode(...image(bits));
    assert.ok(result,"local decoder did not read synthetic barcode "+expected);
    assert.equal(result.lookup,expected);
}
assert.equal(decode(...image(ean13("4006381333932"))),null);
assert.equal(decode(...image("0".repeat(95))),null);
console.log("Local decoder: EAN-13, UPC-A, EAN-8, invalid checksum and blank image passed; UPC-E manual expansion passed.");

// Browser lifecycle with synthetic camera pixels: no permission request on
// load, one explicit start, stop after a decoded barcode, delayed permission
// cancellation releases late stream, and no automatic search submission.
const fs=require("node:fs"), vm=require("node:vm");
function fakeBrowser(camera, frame) {
    const elements={};
    const listeners={};
    const eventTarget=()=>({events:{},value:"",hidden:false,disabled:false,textContent:"",
        addEventListener(type,fn){this.events[type]=fn;},focus(){}});
    for (const id of ["barcode-start","barcode-stop","barcode-video","barcode-canvas","barcode-status","barcode-review","barcode-query","barcode-format","barcode-search-form"])
        elements[id]=eventTarget();
    const video=elements["barcode-video"];
    Object.assign(video,{videoWidth:frame[1],videoHeight:frame[2],play:async()=>{},pause(){}});
    const rgba=new Uint8ClampedArray(frame[0].length*4);
    for (let i=0;i<frame[0].length;i++) rgba.fill(frame[0][i],i*4,i*4+4);
    elements["barcode-canvas"].getContext=()=>({drawImage(){},getImageData(){return {data:rgba};}});
    const document={hidden:false,getElementById:id=>elements[id],addEventListener:(type,fn)=>listeners[type]=fn};
    const window={ZXing:zxing,isSecureContext:true,addEventListener:(type,fn)=>listeners[type]=fn};
    const navigator={mediaDevices:{getUserMedia:camera}};
    vm.runInNewContext(fs.readFileSync(require.resolve("../web_static/barcode_scan.js"),"utf8"),
        {window,document,navigator,Uint8ClampedArray,Map,setTimeout:()=>1,clearTimeout:()=>{}});
    return elements;
}
async function lifecycle() {
    const frame=image(ean13("4006381333931"));
    let requests=0,stops=0;
    const track={stop(){stops++;},addEventListener(){}};
    const stream={getTracks:()=>[track],getVideoTracks:()=>[track]};
    const elements=fakeBrowser(async constraints=>{
        requests++;assert.equal(constraints.audio,false);assert.equal(constraints.video.facingMode.ideal,"environment");
        return stream;
    },frame);
    assert.equal(requests,0);
    await elements["barcode-start"].events.click();
    assert.equal(requests,1);
    assert.equal(stops,1);
    assert.equal(elements["barcode-query"].value,"4006381333931");
    assert.equal(elements["barcode-start"].disabled,false);
    assert.equal(elements["barcode-video"].srcObject,null);
    let resolveCamera;
    const delayed=fakeBrowser(()=>new Promise(resolve=>{resolveCamera=resolve;}),frame);
    const pending=delayed["barcode-start"].events.click();
    delayed["barcode-stop"].events.click();
    resolveCamera(stream);
    await pending;
    assert.equal(stops,2);
    assert.equal(delayed["barcode-query"].value,"");
    assert.equal(delayed["barcode-start"].disabled,false);
    console.log("Camera lifecycle mock: explicit start, local detection release, delayed permission cancellation passed.");
}
lifecycle().catch(error=>{console.error(error);process.exitCode=1;});
