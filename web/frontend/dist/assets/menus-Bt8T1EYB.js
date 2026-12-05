import{a}from"./index-CZlu5qPw.js";const m={list:()=>a.get("/menus").then(e=>e.data),get:e=>a.get(`/menus/${e}`).then(t=>t.data),create:e=>a.post("/menus",e).then(t=>t.data),update:(e,t)=>a.post(`/menus/${e}`,t).then(n=>n.data),delete:e=>a.delete(`/menus/${e}`).then(t=>t.data)};export{m};
//# sourceMappingURL=menus-Bt8T1EYB.js.map
