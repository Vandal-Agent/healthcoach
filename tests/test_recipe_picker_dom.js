// Optional real DOM integration test: npm install --prefix /tmp/recipe-js jsdom
// Run with NODE_PATH=/tmp/recipe-js/node_modules PYTHON=/path/to/venv/bin/python node tests/test_recipe_picker_dom.js
const assert=require("node:assert/strict");
const {JSDOM}=require("jsdom");
const {execFileSync}=require("node:child_process");
const fs=require("node:fs");
const path=require("node:path");
const root=path.resolve(__dirname,"..");
const py=process.env.PYTHON||"python";
const html=execFileSync(py,["-c",`import sys
sys.path.insert(0,"tests")
from test_private_web_recipe_picker import RecipePickerTests
test=RecipePickerTests("test_picker_rendered")
test.setUp()
try:
    print(test.page.data.decode())
finally:
    test.doCleanups()`],{cwd:root,encoding:"utf8"});
const dom=new JSDOM(html,{url:"https://healthcoach.example/recipes/new",runScripts:"outside-only"});
const w=dom.window,d=w.document;
w.HTMLElement.prototype.scrollIntoView=function(){};
w.HTMLMediaElement.prototype.pause=function(){};
const lookupCalls=[];
const cheese={food_id:2,nutrition_version_id:2,canonical_name:"Test cheese",serving_description:"100 g",calories:80,pantry_count:0};
const pear={food_id:3,nutrition_version_id:3,canonical_name:"Pear",serving_description:"100 g",calories:60,pantry_count:0,
            verification_status:"verified",verification_source:"fdc.nal.usda.gov",protein_g:1,carbohydrates_g:12,fat_g:0,fiber_g:2,sugar_g:8,sodium_mg:1};
w.fetch=async (url,opts)=>{
    const data=Object.fromEntries(opts.body.entries());lookupCalls.push({url,data});
    const body=url.endsWith("/lookup")?(data.barcode_format?{saved:cheese}:{candidates:[{name:"Pear",brand:"",kind:"Foundation",candidate:"{}",barcode:"",action:"lookup-token"}]}):
       url.endsWith("/select")?{food:pear,food_json:JSON.stringify(pear),barcode:"",action:"save-token"}:{saved:pear};
    return {ok:true,headers:{get:()=>"application/json"},json:async()=>body};
};
for(const file of ["barcode_scan.js","recipe_editor.js"])w.eval(fs.readFileSync(path.join(root,"web_static",file),"utf8"));
const get=id=>d.getElementById(id);
const fill=(el,v)=>{el.value=v;el.dispatchEvent(new w.Event("input",{bubbles:true}));};
const tick=()=>new Promise(resolve=>setTimeout(resolve,5));
const visibleRows=()=>[...d.querySelectorAll(".recipe-ingredient")].filter(x=>!x.hidden);
(async()=>{
    assert.equal(get("recipe-picker").hidden,false);
    assert.equal(visibleRows().length,0);
    fill(get("recipe-food-search"),"apple");
    assert.equal(get("recipe-food-results").querySelectorAll("button").length,1);
    get("recipe-food-results").querySelector("button").click();
    assert.equal(visibleRows().length,1);
    fill(visibleRows()[0].querySelector('[name="amount"]'),"100 g");
    fill(d.querySelector('#recipe-form [name="name"]'),"Recipe draft");
    fill(d.querySelector('#recipe-form [name="steps"]'),"Mix and serve");
    get("recipe-show-scan").click();
    fill(get("barcode-query"),"036000291452");
    get("barcode-search-form").dispatchEvent(new w.Event("submit",{bubbles:true,cancelable:true}));
    await tick();get("recipe-provider-results").querySelector("button").click();
    fill(visibleRows()[1].querySelector('[name="amount"]'),"50 g");
    fill(get("recipe-food-search"),"pear");
    get("recipe-online").click();
    await tick();get("recipe-provider-results").querySelector("button").click();
    await tick();get("recipe-provider-results").querySelector("button.primary").click();
    await tick();fill(visibleRows()[2].querySelector('[name="amount"]'),"25 g");
    assert.deepEqual(visibleRows().map(r=>r.querySelector('[name="amount"]').value),["100 g","50 g","25 g"]);
    assert.equal(d.querySelector('#recipe-form [name="name"]').value,"Recipe draft");
    assert.equal(d.querySelector('#recipe-form [name="steps"]').value,"Mix and serve");
    assert.equal(lookupCalls.length,4);
    assert.ok(lookupCalls.every(x=>x.url.startsWith("/recipes/ingredients/")));
    get("recipe-form").dispatchEvent(new w.Event("submit",{bubbles:true,cancelable:true}));
    assert.equal(d.querySelector('[name="editor_mode"]').value,"versioned");
    assert.deepEqual(visibleRows().map(r=>r.querySelector('[name="ingredient_version"]').value),["1","2","3"]);
    console.log("Rendered recipe DOM: search, barcode, online review, amount and draft preservation passed.");
    w.close();
})().catch(err=>{console.error(err);w.close();process.exitCode=1;});
