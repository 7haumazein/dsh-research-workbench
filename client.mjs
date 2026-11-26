import React from 'react';
export const inject = ['slots'];
function Panel(){return React.createElement('iframe',{src:'http://127.0.0.1:3081/',title:'研报知识库',style:{width:'100%',height:'100%',border:0,minHeight:'80vh'}})}
function Icon(){return React.createElement('span',{'aria-hidden':true},'▤')}
export function apply(ctx){
 ctx.slots.inject('main',()=>ctx.slots.register({name:'main',key:'research-library'},Panel));
 ctx.slots.inject('sidebar.panellist',()=>ctx.slots.register({name:'sidebar.panellist',id:'research-library',label:'研报知识库',order:5},Icon));
}
