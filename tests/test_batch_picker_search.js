"use strict";
const assert=require("node:assert/strict");
// Minimal synthetic DOM: moving actual row objects preserves the values and
// checked status, as in the real browser.
function node(dataset={}) {
  return {dataset,hidden:false,children:[],listeners:{},parentNode:null,textContent:"",
    addEventListener(name,callback){this.listeners[name]=callback;},
    insertBefore(child,before){
      if(child.parentNode){const old=child.parentNode.children;old.splice(old.indexOf(child),1);}
      const i=before?this.children.indexOf(before):this.children.length;
      this.children.splice(i,0,child);child.parentNode=this;return child;
    },
    appendChild(child){return this.insertBefore(child,null);},
    get nextSibling(){const a=this.parentNode?.children||[];return a[a.indexOf(this)+1]||null;}
  };
}
function row(group,name,aliases="",checked=false){
  const r=node({group,name,aliases,search:name+" "+aliases});
  r.box={checked};r.qty={value:"2.5",disabled:false};
  r.querySelector=(s)=>s.includes("checkbox")?r.box:r.qty;
  return r;
}
const picker=node({smartSearch:"1"});
const favorite=row("favorite","Usual turkey deluxe","",true);
const recent=row("recent","Turkey sandwich");
const exact=row("library","Different saved item","usual turkey");
const favoriteHead=node({group:"favorite"}),recentHead=node({group:"recent"}),libraryHead=node({group:"library"});
const exactBox=node(),count=node(),empty=node(),submit={disabled:false};
for(const child of [exactBox,favoriteHead,favorite,recentHead,recent,libraryHead,exact,empty])picker.appendChild(child);
picker.querySelectorAll=s=>s===".batch-row"?[favorite,recent,exact]:[favoriteHead,recentHead,libraryHead];
picker.querySelector=s=>submit;
const search=node();search.value="";
global.document={querySelector(s){return ({"#batch-search":search,"#batch-picker":picker,"#batch-count":count,"#batch-empty":empty,"#batch-exact":exactBox})[s];},createComment(){return node();}};
require("../web_static/batch_picker.js");
assert.equal(exact.hidden,true);
search.value="usual turkey";search.listeners.input();
assert.equal(exact.hidden,false);
assert.equal(exact.parentNode,exactBox,"exact alias must surface above broader rows");
assert.equal(favorite.hidden,false,"checked broader row must remain visible");
assert.equal(favorite.box.checked,true);
assert.equal(favorite.qty.value,"2.5");
assert.equal(exact.box.checked,false,"search must not auto-select");
exact.box.checked=true;exact.qty.value="0.75";picker.listeners.change();
search.value="something else";search.listeners.input();
assert.equal(exact.hidden,false,"checked row survives another query");
assert.equal(exact.parentNode,picker,"row returns to original group");
assert.equal(exact.qty.value,"0.75");
search.value="";search.listeners.input();
assert.equal(favorite.hidden,false);assert.equal(recent.hidden,false);
assert.equal(exact.hidden,false);assert.equal(exact.qty.disabled,false);
assert.equal(libraryHead.hidden,false);
assert.equal(count.textContent,"2 selected");
console.log("Batch search exact promotion, original grouping and selected amounts verified.");
