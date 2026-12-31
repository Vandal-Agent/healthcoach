"use strict";
(function(){
    const norm = value => String(value||"").toLowerCase().replace(/[^a-z0-9]+/g," ").trim();
    function rankRecipeFoods(items, query) {
        const q=norm(query), terms=q.split(/\s+/).filter(Boolean);
        const rank=food=>{
            const name=norm(food.canonical_name);
            const aliases=String(food.aliases||"").split(" | ").map(norm);
            const search=[name,norm(food.brand),...aliases].join(" ");
            if (terms.length&&!terms.every(t=>search.includes(t))) return null;
            return [q && (name===q || aliases.includes(q)) ? 0 : 1, food.pantry_count?0:1,name];
        };
        return items.map(food=>({food,rank:rank(food)})).filter(x=>x.rank)
            .sort((a,b)=>a.rank[0]-b.rank[0]||a.rank[1]-b.rank[1]||a.rank[2].localeCompare(b.rank[2])||a.food.food_id-b.food.food_id)
            .map(x=>x.food);
    }
    if (typeof module==="object"&&module.exports) {module.exports={rankRecipeFoods};return;}
    const byId=id=>document.getElementById(id);
    const rows=byId("recipe-ingredients"), template=byId("recipe-ingredient-template"),
        add=byId("recipe-add-ingredient"), form=byId("recipe-form"), picker=byId("recipe-picker");
    if(!rows||!template||!add||!form||!picker)return;
    const search=byId("recipe-food-search"), results=byId("recipe-food-results"), provider=byId("recipe-provider-results"),
        status=byId("recipe-picker-status"), scanner=byId("recipe-scanner"), showScan=byId("recipe-show-scan"),
        online=byId("recipe-online"), count=byId("recipe-count");
    let foods=new Map(JSON.parse(byId("recipe-food-data").textContent).map(f=>[String(f.food_id),f]));
    let target=null, busy=false, lastCallStatus=null;
    const list=()=>[...rows.querySelectorAll(".recipe-ingredient")];
    const select=row=>row.querySelector('select[name="ingredient_id"]');
    const amount=row=>row.querySelector('input[name="amount"]');
    const blank=row=>!select(row).value&&!amount(row).value&&!row.querySelector(".recipe-original");
    const free=()=>list().find(blank);
    function node(tag,text,cls){
        const el=document.createElement(tag);el.textContent=text||"";if(cls)el.className=cls;return el;
    }
    function button(text,fn,cls="quiet"){
        const el=node("button",text,cls);el.type="button";el.addEventListener("click",fn);return el;
    }
    function describe(food){
        return [food.brand,food.serving_description,food.calories!=null?food.calories+" kcal":null,food.pantry_count?"In pantry":null].filter(Boolean).join(" · ");
    }
    function hydrate(row){
        const selected=select(row),f=foods.get(selected.value),chosen=row.querySelector(".recipe-chosen");
        row.querySelector(".recipe-select-label").hidden=true;
        chosen.hidden=false;
        row.querySelector(".recipe-chosen-name").textContent=f?f.canonical_name:(selected.value==="unavailable"?selected.options[selected.selectedIndex].text:"Choose ingredient");
        row.querySelector(".recipe-chosen-serving").textContent=f?describe(f):"Search or scan for a replacement.";
        row.querySelector('input[name="ingredient_version"]').value=f?String(f.nutrition_version_id):"";
        row.hidden=blank(row);
    }
    function refresh(){
        list().forEach(hydrate);
        count.textContent=list().filter(x=>foods.has(select(x).value)).length+" selected";
        add.disabled=!free()&&list().length>=30;
    }
    function focusSearch(row=null){
        target=row;
        if(row)status.textContent="Choose a replacement for this ingredient.";
        else status.textContent="Choose another ingredient.";
        search.focus(); picker.scrollIntoView({block:"start"});
    }
    function choose(food){
        if(busy)return false;
        let row=target&&rows.contains(target)?target:free();
        if(!row&&list().length>=30){status.textContent="Choose up to 30 ingredients; remove one first.";return false;}
        if(!row){rows.append(template.content.cloneNode(true));row=list().at(-1);}
        const selected=select(row),id=String(food.food_id),old=selected.value;
        foods.set(id,food);
        if(![...selected.options].some(o=>o.value===id)){
            const opt=node("option",food.canonical_name+" ("+food.serving_description+")");opt.value=id;selected.append(opt);
        }
        selected.value=id;
        if(old!==id&&old&&old!=="unavailable")amount(row).value="";
        const warning=row.querySelector(".recipe-version-warning");if(warning&&old!==id)warning.remove();
        target=null;
        hydrate(row);refresh();
        status.textContent=food.canonical_name+" added. Enter its amount below.";
        search.value="";provider.replaceChildren();renderResults();
        amount(row).focus();row.scrollIntoView({block:"center"});
        return true;
    }
    function renderResults(){
        results.replaceChildren();
        const q=search.value;
        const matches=rankRecipeFoods([...foods.values()],q).slice(0,q.trim()?12:5);
        if(!matches.length){results.append(node("p","No matching verified saved foods. Try online search or complete a package label in Food Library.","muted"));return;}
        for(const f of matches){
            const b=button("",()=>choose(f),"recipe-food-option");
            b.append(node("strong",f.canonical_name),node("small",describe(f)));
            results.append(b);
        }
    }
    async function call(url,data){
        if(busy)return null;
        busy=true;online.disabled=true;lastCallStatus=null;
        status.textContent="Looking up ingredient…";
        try{
            const body=new URLSearchParams({csrf:form.querySelector('[name="csrf"]').value});
            for(const [key,value] of Object.entries(data)){
                if(Array.isArray(value)){for(const item of value)body.append(key,item);}
                else body.append(key,value);
            }
            const r=await fetch(url,{method:"POST",body,credentials:"same-origin"});
            lastCallStatus=r.status;
            if(!r.ok||!r.headers.get("content-type")?.includes("application/json")){
                const html=await r.text();
                const doc=new DOMParser().parseFromString(html,"text/html");
                status.textContent=r.redirected?"Your session expired. Reopen HealthCoach to continue.":(doc.querySelector("main p")?.textContent||"Lookup could not finish. Your recipe is unchanged.");
                return null;
            }
            return await r.json();
        }catch(_){status.textContent="Connection failed. Your recipe is unchanged; try again.";return null;}
        finally{busy=false;online.disabled=false;}
    }
    async function lookup(data){
        provider.replaceChildren();
        const reply=await call(picker.dataset.lookup,data);
        if(!reply)return;
        if(reply.saved){provider.append(button("Add "+reply.saved.canonical_name+" · "+describe(reply.saved),()=>choose(reply.saved),"primary"));status.textContent="Saved barcode match. Confirm the correct package.";return;}
        status.textContent=reply.unavailable?"Some providers are unavailable.":"Choose the correct online result.";
        if(!reply.candidates?.length){provider.append(node("p","No matching online food. Try another name or complete a package label in Food Library.","muted"));return;}
        for(const c of reply.candidates)provider.append(button([c.name,c.brand,c.kind].filter(Boolean).join(" · "),()=>review(c),"recipe-food-option"));
    }
    async function review(c){
        const r=await call(picker.dataset.select,{candidate:c.candidate,barcode:c.barcode,action:c.action});
        if(!r)return;
        provider.replaceChildren();
        const f=r.food;
        provider.append(node("h3",f.canonical_name+" — review nutrition"),node("p",[f.brand,f.serving_description,f.verification_source].filter(Boolean).join(" · ")));
        const labels={calories:"Calories (kcal)",protein_g:"Protein (g)",carbohydrates_g:"Carbohydrates (g)",fat_g:"Fat (g)",fiber_g:"Fiber (g)",sugar_g:"Sugar (g)",sodium_mg:"Sodium (mg)"};
        const needsLabel=r.needs_label===true;
        const community=f.verification_status!=="verified";
        const labelFields={};
        if(needsLabel){
            provider.append(node("p","Some nutrition information is missing. Check the actual package and complete all values for one serving. Leave nothing blank; enter 0 only when the label says zero."));
            const labelField=(key,labelText,value,type)=>{
                const label=node("label",labelText);
                const input=document.createElement("input");
                input.name="label_"+key;input.type=type;input.required=true;
                input.value=value==null?"":String(value);
                if(type==="number"){input.min="0";input.max="1000000";input.step="any";input.inputMode="decimal";}
                else{input.maxLength=200;input.placeholder="e.g. 30 g or 1 bag (30 g)";}
                label.append(input);provider.append(label);labelFields[key]=input;
            };
            labelField("serving","Serving size from package",f.serving_description,"text");
            for(const [key,label] of Object.entries(labels))labelField(key,label,f[key],"number");
            provider.append(node("p","If the serving size changes, recheck every nutrition value for that serving.","muted"));
        }else{
            const dl=node("dl","","recipe-nutrient-list");
            for(const [key,label] of Object.entries(labels)){dl.append(node("dt",label),node("dd",String(f[key])));}
            provider.append(dl);
        }
        let checkbox=null;
        if(community||needsLabel){
            const label=node("label","");checkbox=document.createElement("input");checkbox.type="checkbox";
            label.append(checkbox,document.createTextNode(" I checked the serving size and every value against the package label."));
            provider.append(label);
            for(const input of Object.values(labelFields))input.addEventListener("input",()=>{checkbox.checked=false;});
        }
        const favorites=node("div","","recipe-favorite-options");
        favorites.setAttribute("role","group");favorites.setAttribute("aria-label","Optional meal favorites");
        favorites.append(node("h3","Add to my favorites (optional)"),node("p","Choose any combination. New favorites use 1 serving; existing amounts stay unchanged.","muted"));
        const grid=node("div","","recipe-favorite-grid");
        const favoriteFields=[];
        for(const [value,title] of [["breakfast","Breakfast"],["lunch","Lunch"],["dinner","Dinner"],["afternoon snack","Snack"]]){
            const label=node("label","");const input=document.createElement("input");
            input.type="checkbox";input.name="favorite_meals";input.value=value;
            label.append(input,document.createTextNode(" "+title));grid.append(label);favoriteFields.push(input);
        }
        favorites.append(grid);provider.append(favorites);
        const save=button("Save food and add to recipe",async ()=>{
            if((community||needsLabel)&&!checkbox.checked){status.textContent="Check the package label first.";return;}
            const edits={};
            if(needsLabel){
                for(const [key,input] of Object.entries(labelFields)){
                    const value=input.value.trim();
                    if(!value||!input.checkValidity()||(key!=="serving"&&(!Number.isFinite(Number(value))||Number(value)<0))){
                        status.textContent="Complete every package-label field. Enter zero only when the label says zero.";
                        input.focus();return;
                    }
                    edits[input.name]=value;
                }
            }
            if(!target&&!free()&&list().length>=30){status.textContent="Remove an ingredient first.";return;}
            save.disabled=true;
            const saved=await call(picker.dataset.save,{food:r.food_json,barcode:r.barcode,action:r.action,confirmed:"yes",label_checked:(community||needsLabel)?"yes":"",favorite_meals:favoriteFields.filter(x=>x.checked).map(x=>x.value),...edits});
            if(saved?.saved){
                if(choose(saved.saved)&&favoriteFields.some(x=>x.checked))status.textContent+=" Selected meal favorites saved.";
            }
            else if(needsLabel&&(lastCallStatus===400||lastCallStatus==null)){
                // The endpoint validates a label draft before consuming
                // its action token. Keep the edited values on screen.
                save.disabled=false;
            }else provider.append(node("p","If the result expired, search again. The recipe draft is still here.","muted"));
        },"primary");
        provider.append(save,button("Cancel lookup",()=>{provider.replaceChildren();status.textContent="Lookup canceled. Recipe unchanged.";}));
        status.textContent="Review the serving and nutrition before saving. Nothing will be logged.";
    }
    list().forEach(hydrate);
    picker.hidden=false;
    search.addEventListener("input",renderResults);
    online.addEventListener("click",()=>lookup({query:search.value}));
    showScan.addEventListener("click",()=>{
        scanner.hidden=!scanner.hidden;showScan.setAttribute("aria-expanded",String(!scanner.hidden));
        if(scanner.hidden)byId("barcode-stop").click();
    });
    byId("barcode-search-form").addEventListener("submit",e=>{
        if(e.defaultPrevented)return;
        e.preventDefault();
        lookup({query:byId("barcode-query").value,barcode_format:byId("barcode-format").value});
    });
    add.addEventListener("click",()=>focusSearch());
    rows.addEventListener("click",e=>{
        if(e.target.classList.contains("recipe-change")){focusSearch(e.target.closest(".recipe-ingredient"));return;}
        if(!e.target.classList.contains("remove-recipe-ingredient"))return;
        const row=e.target.closest(".recipe-ingredient");if(row===target)target=null;
        row.remove();if(!list().length)rows.append(template.content.cloneNode(true));refresh();
    });
    form.addEventListener("submit",e=>{
        if(busy){e.preventDefault();status.textContent="Wait until your ingredient lookup finishes.";return;}
        form.querySelector('[name="action"]').value=form.querySelector('[name="ui_action"]').value;
        form.querySelector('[name="editor_mode"]').value="versioned";
    });
    refresh();renderResults();
})();
