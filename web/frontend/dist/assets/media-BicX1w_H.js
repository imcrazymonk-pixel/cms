import{a as t}from"./index-_eLn9XOo.js";const o={list:()=>t.get("/media").then(a=>a.data),upload:a=>t.post("/media/upload",a,{headers:{"Content-Type":"multipart/form-data"}}).then(e=>e.data),delete:a=>t.post("/media/delete",{path:a}).then(e=>e.data),rename:(a,e)=>t.post("/media/rename",{path:a,name:e}).then(d=>d.data)};export{o as m};
//# sourceMappingURL=media-BicX1w_H.js.map
