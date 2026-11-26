import {createServer} from 'node:http';
export async function modelBridge(ctx, token){
 const calls=new Map(), cancellations=new Set();
 const server=createServer(async(req,res)=>{
  res.setHeader('Content-Type','application/json');
  if(req.headers.authorization!==`Bearer ${token}`){res.writeHead(403);res.end('{}');return}
  if(req.method==='GET'){res.end(JSON.stringify([...calls.values()]));return}
  const id=crypto.randomUUID();const activity={id,status:'connecting',started_at:Date.now(),reasoning:'',characters:0};calls.set(id,activity);
  let iterator, cancelled=false;
  const cancel=()=>{if(cancelled||res.writableEnded)return;cancelled=true;activity.status='cancelled';activity.finished_at=Date.now();if(iterator?.return)Promise.resolve(iterator.return()).catch(()=>{});};
  cancellations.add(cancel);res.once('close',cancel);
  for(const [key,value] of calls)if(calls.size>20&&value.status!=='streaming'&&value.status!=='connecting')calls.delete(key);
  try{
   let raw='';for await(const chunk of req)raw+=chunk;
   const data=JSON.parse(raw);
   activity.image=Boolean(data.image);
   const selection=ctx.agentDefaultModel.currentSelection();
   const {provider,model:modelId,reasoningEffort}=selection;
   const registered=ctx.llm.listProviders().find(p=>p.id===provider);
   if(!registered)throw Error('DSH默认模型提供方尚未就绪，请检查账号连接');
   if(!/deepseek/i.test(provider+' '+registered.name))throw Error('请将DSH默认模型设为DeepSeek；研究插件不会调用其他模型');
   if(!modelId)throw Error('请在DSH设置中选择DeepSeek默认模型');
   const model={id:modelId};
   const effort=data.enable_thinking===false?'off':reasoningEffort;
   const maxTokens=(data.max_tokens||8192)+(effort&&effort!=='off'?16384:0);
   Object.assign(activity,{provider,model:model.id,status:'streaming'});
   const content=[{type:'text',text:data.text||'请返回JSON'}];
   if(data.image){
    const refs=await ctx.attachments.saveImages([{data:Buffer.from(data.image.data,'base64'),mediaType:data.image.mediaType,name:data.image.name}]);
    content.push({type:'image',attachment:refs[0]});
   }
   let text='',finish;
   if(cancelled)throw Error('请求已断开');
   iterator=ctx.llm.stream({provider,model:model.id,...(effort?{reasoningEffort:effort}:{}),system:data.prompt,messages:[{role:'user',content}],maxTokens})[Symbol.asyncIterator]();
   for await(const chunk of {[Symbol.asyncIterator]:()=>iterator}){
    if(cancelled)break;
    if(chunk.type==='text-delta'){text+=chunk.text;activity.characters=text.length;}
    if(chunk.type==='reasoning-delta')activity.reasoning+=chunk.text;
    if(chunk.type==='finish')finish=chunk.reason;
   }
   if(cancelled)throw Error('请求已取消');
   if(!finish||['error','aborted'].includes(finish.kind))throw Error(finish?.failure?.message||'DeepSeek未正常返回');
   if(!text.trim())throw Error(finish.kind==='max-tokens'?'DeepSeek思考已耗尽输出预算，未生成正文；本次未完成':'DeepSeek未返回可用正文');
   activity.status='completed';activity.finished_at=Date.now();
   res.end(JSON.stringify({choices:[{message:{content:text}}],model:model.id,provider,finish_reason:finish.kind}));
  }catch(e){activity.status=cancelled?'cancelled':'failed';activity.error=e.message;if(!res.destroyed){res.writeHead(500);res.end(JSON.stringify({error:e.message}))}}
  finally{cancellations.delete(cancel);res.off('close',cancel)}
 });
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve)});
 ctx.effect(()=>()=>{for(const cancel of cancellations)cancel();server.close()});
 return `http://127.0.0.1:${server.address().port}`;
}
