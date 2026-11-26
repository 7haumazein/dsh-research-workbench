// Build the small dependency-free client into DSH's factory registration format.
import {readFileSync,writeFileSync} from 'node:fs';
const source=new URL('./client.mjs',import.meta.url);
const body=readFileSync(source,'utf8').replace(/^\uFEFF/,'')
 .replace("import React from 'react';", "const React = require('react');")
 .replace('export const inject', 'const inject').replace('export function apply','function apply');
writeFileSync(new URL('./client.js',import.meta.url),
 `window.__ModuleLoader__.load({id:'dsh-research-workbench',factory:require=>{\n${body}\nreturn {inject,apply};\n}});\n`);
