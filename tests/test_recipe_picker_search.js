const assert=require("node:assert/strict");
const {rankRecipeFoods}=require("../web_static/recipe_editor.js");
const items=[
 {food_id:1,canonical_name:"Dark chocolate",brand:"Example",aliases:"Cocoa chocolate",pantry_count:0},
 {food_id:2,canonical_name:"Chocolate chips",brand:"Example",aliases:"",pantry_count:1},
 {food_id:3,canonical_name:"Almond flour",brand:"Other",aliases:"",pantry_count:1}
];
assert.deepEqual(rankRecipeFoods(items,"dark chocolate").map(x=>x.food_id),[1]);
assert.deepEqual(rankRecipeFoods(items,"choc").map(x=>x.food_id),[2,1]);
assert.deepEqual(rankRecipeFoods(items,"cocoa chocolate").map(x=>x.food_id),[1]);
assert.deepEqual(rankRecipeFoods(items,"").map(x=>x.food_id),[3,2,1]);
assert.deepEqual(rankRecipeFoods(items,"no match"),[]);
console.log("Recipe search exact, partial, alias, and pantry priority passed.");
