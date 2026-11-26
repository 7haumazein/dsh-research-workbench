import {modelBridge} from './model-bridge.mjs';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'research-workbench';
export const inject = ['tools','llm','agentDefaultModel','attachments'];
export async function apply(ctx, config = {}) {
  config = {projectRoot: fileURLToPath(new URL('./runtime/', import.meta.url)), python: 'python', ...config};
  const token = randomBytes(32).toString('hex');
  const modelURL = await modelBridge(ctx, token);
  const child = spawn(config.python, ['-m', 'cufelo.dsh_bridge'], {
    cwd: config.projectRoot, windowsHide: true,
    env: {...process.env, PYTHONPATH: config.projectRoot + '/src', PYTHONIOENCODING:'utf-8', RESEARCH_BRIDGE_TOKEN: token, DSH_MODEL_URL:modelURL, DSH_MODEL_TOKEN:token, RESEARCH_DSH_ONLY:'1', RESEARCH_PARENT_PIPE:'1'},
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  child.stdout.on('data', data => console.log(String(data).trim()));
  child.stderr.on('data', data => console.error(String(data).trim()));
  child.on('error', error => console.error('Research bridge failed:', error.message));
  ctx.effect(() => () => child.kill());
  const register = (name, description, parameters, execute) => ctx.tools.register(defineTool({
    name, description, parameters,
    output: {schema: {type:'string'}, render: (_args, value) => [{type:'text',text:value}]},
    execute: async args => JSON.stringify(await execute(args)),
  }));
  register('research_workbench', '打开研报工作台：PDF可上传转换并导入，已有MD可用保存证据联调；不是新一轮DeepSeek研究。普通对话不创建个人Skill。', {},
    async () => ({url:'http://127.0.0.1:3081', mode:'saved_evidence'}));
  register('research_reports', '列出可用于基础联调的已有MD研报。', {},
    async () => (await fetch('http://127.0.0.1:3081/api/reports')).json());
  register('research_process_md', '用已有MD和保存证据重新导出知识库；不调用新模型。返回任务ID后查询进度。',
    {report_id:{type:'string',required:true,description:'research_reports返回的报告ID'}},
    async args => (await fetch('http://127.0.0.1:3081/api/process',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Token':token},body:JSON.stringify(args)})).json());
  register('research_job', '查看研报处理任务进度和结果入口。',
    {job_id:{type:'string',required:true,description:'任务ID'}},
    async args => (await fetch('http://127.0.0.1:3081/api/jobs/'+encodeURIComponent(args.job_id))).json());
  register('research_choose_path', '打开本机选择窗口，选择MD文件或成果保存文件夹。',
    {kind:{type:'string',required:true,description:'md 或 output'}},
    async args => (await fetch('http://127.0.0.1:3081/api/choose',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Token':token},body:JSON.stringify(args)})).json());
  register('research_process_selected', '处理用户所选MD，保存Obsidian成果到指定文件夹。通过宿主DeepSeek分析，不调用其他模型。',
    {md_path:{type:'string',required:true,description:'用户选择的MD完整路径'},output_dir:{type:'string',required:true,description:'用户选择的成果父目录'}},
    async args => (await fetch('http://127.0.0.1:3081/api/process-selected',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Token':token},body:JSON.stringify(args)})).json());  console.log('[research-workbench] tools registered');
  register('research_refresh_library', '更新已有知识库首页、增量标红和贡献图表，复用已保存分析，不重新调用模型。',
    {output_dir:{type:'string',required:true,description:'已有知识库根目录'}},
    async args => (await fetch('http://127.0.0.1:3081/api/process-selected',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Token':token},body:JSON.stringify({...args,action:'refresh'})})).json());

  register('research_consolidate_library', '调用DSH宿主DeepSeek合并已有知识库的相似内容，每个观点保留一段，新增信息简短标红。',
    {output_dir:{type:'string',required:true,description:'已有知识库根目录'}},
    async args => (await fetch('http://127.0.0.1:3081/api/process-selected',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Token':token},body:JSON.stringify({...args,action:'consolidate'})})).json());

}






