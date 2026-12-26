/* Local retail barcode decoder; no network access or automatic form submission. */
"use strict";
(function () {
    function normalize(value, kind) {
        const text = String(value || "").replace(/[\s-]+/g, "");
        if (!/^[0-9]{8,14}$/.test(text)) return null;
        let code = text;
        if (kind === "upce") {
            if (text.length !== 8 || !/^[01]/.test(text)) return null;
            const b = text.slice(1, 7), last = b[5];
            let expanded;
            if ("012".includes(last)) expanded = b.slice(0, 2) + last + "0000" + b.slice(2, 5);
            else if (last === "3") expanded = b.slice(0, 3) + "00000" + b.slice(3, 5);
            else if (last === "4") expanded = b.slice(0, 4) + "00000" + b[4];
            else expanded = b.slice(0, 5) + "0000" + last;
            code = text[0] + expanded + text[7];
        } else if (kind !== "gtin") return null;
        if (![8,12,13,14].includes(code.length)) return null;
        let total = 0;
        for (let i=code.length-2, offset=0; i>=0; i--, offset++) {
            total += Number(code[i]) * (offset % 2 ? 1 : 3);
        }
        return (10 - total % 10) % 10 === Number(code[code.length-1]) ? code : null;
    }
    function makeDecoder(z) {
        const hints = new Map();
        hints.set(z.DecodeHintType.POSSIBLE_FORMATS, [z.BarcodeFormat.UPC_A,z.BarcodeFormat.EAN_8,z.BarcodeFormat.EAN_13]);
        hints.set(z.DecodeHintType.TRY_HARDER, true);
        const reader = new z.MultiFormatReader();
        reader.setHints(hints);
        return function decode(luma, width, height) {
            try {
                const source = new z.RGBLuminanceSource(luma,width,height);
                const result = reader.decodeWithState(new z.BinaryBitmap(new z.HybridBinarizer(source)));
                const kind = "gtin";
                const text = result.getText();
                const lookup = normalize(text,kind);
                return lookup ? {text,kind,lookup} : null;
            } catch (_) {
                return null;
            }
        };
    }
    if (typeof module === "object" && module.exports) {
        module.exports = {normalize,makeDecoder};
        return;
    }
    const start = document.getElementById("barcode-start");
    if (!start) return;
    const stop = document.getElementById("barcode-stop");
    const video = document.getElementById("barcode-video");
    const canvas = document.getElementById("barcode-canvas");
    const status = document.getElementById("barcode-status");
    const review = document.getElementById("barcode-review");
    const input = document.getElementById("barcode-query");
    const format = document.getElementById("barcode-format");
    const form = document.getElementById("barcode-search-form");
    let stream = null, timer = null, generation = 0, running = false;
    const release = (s) => { if (s) for (const track of s.getTracks()) track.stop(); };
    function stopCamera(message) {
        generation += 1;
        running = false;
        if (timer !== null) clearTimeout(timer);
        timer = null;
        release(stream); stream = null;
        video.pause();
        video.srcObject = null;
        video.hidden = true;
        canvas.width = canvas.height = 1;
        start.disabled = false; stop.disabled = true;
        if (message) status.textContent = message;
    }
    function showReview() {
        const code = normalize(input.value,format.value);
        if (!input.value) review.textContent = "Compare the digits with the printed package before searching.";
        else if (!code) review.textContent = "Check the digits and barcode format. The checksum is not valid.";
        else if (format.value === "upce") review.textContent = "UPC-E lookup uses expanded UPC-A: " + code + ". Review the printed code before searching.";
        else review.textContent = "Valid check digit. Review all digits against the package before searching.";
        return code;
    }
    input.addEventListener("input",showReview);
    format.addEventListener("change",showReview);
    form.addEventListener("submit",event => {
        if (!showReview()) { event.preventDefault(); input.focus(); return; }
        stopCamera();
    });
    stop.addEventListener("click",()=>stopCamera("Camera stopped. Enter a barcode or restart scanning."));
    document.addEventListener("visibilitychange",()=> {
        if (document.hidden && running) stopCamera("Camera stopped while this page was hidden.");
    });
    window.addEventListener("pagehide",()=>stopCamera());
    start.addEventListener("click",async () => {
        if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.ZXing) {
            status.textContent = "Camera scanning is unavailable here. Enter the barcode digits or use a package photo.";
            return;
        }
        stopCamera();
        const attempt = generation;
        running = true; start.disabled = true; stop.disabled = false;
        status.textContent = "Requesting camera access…";
        try {
            const obtained = await navigator.mediaDevices.getUserMedia({
                video:{facingMode:{ideal:"environment"},width:{ideal:1280},height:{ideal:720}},audio:false
            });
            if (generation !== attempt || document.hidden) { release(obtained); return; }
            stream=obtained;
            video.hidden=false; video.srcObject=stream;
            await video.play();
            if (generation !== attempt) return;
            const decode = makeDecoder(window.ZXing);
            const context = canvas.getContext("2d",{willReadFrequently:true});
            if (!context) throw new Error("Canvas unavailable");
            status.textContent = "Camera ready. Hold the barcode in view.";
            const cycle = () => {
                if (generation !== attempt || !running) return;
                if (video.videoWidth && video.videoHeight) {
                    // At most ~1 megapixel per attempt, no encoding/upload of
                    // camera frames, with a brief pause between attempts.
                    const scale=Math.min(1,960/video.videoWidth,720/video.videoHeight);
                    const w=Math.max(1,Math.floor(video.videoWidth*scale));
                    const h=Math.max(1,Math.floor(video.videoHeight*scale));
                    try {
                        if (canvas.width!==w || canvas.height!==h) { canvas.width=w;canvas.height=h; }
                        context.drawImage(video,0,0,w,h);
                        const rgba=context.getImageData(0,0,w,h).data;
                        const luma=new Uint8ClampedArray(w*h);
                        for (let i=0,j=0;i<rgba.length;i+=4,j++) luma[j]=(rgba[i]*77+rgba[i+1]*150+rgba[i+2]*29)>>8;
                        const result=decode(luma,w,h);
                        if (result) {
                            input.value=result.text; format.value=result.kind; showReview();
                            stopCamera("Barcode detected. Camera stopped; review the digits below.");
                            return;
                        }
                    } catch (_) {
                        stopCamera("Could not read the camera image. Enter the barcode manually or try again.");
                        return;
                    }
                }
                timer=setTimeout(cycle,300);
            };
            for (const track of stream.getVideoTracks()) track.addEventListener("ended",()=>{
                if (generation===attempt) stopCamera("Camera disconnected. Enter a barcode or restart scanning.");
            });
            cycle();
        } catch (_) {
            if (generation===attempt) stopCamera("Camera access was denied or unavailable. Check camera permission, or enter digits manually.");
        }
    });
})();
