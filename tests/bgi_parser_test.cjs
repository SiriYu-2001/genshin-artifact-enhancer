// Public synthetic fixtures; no account data or screenshots.
const fs=require('node:fs');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const parser=new Function(fs.readFileSync(path.join(root,'bgi/parser.js'),'utf8'))();
const mappings={sets:{Example:'测试套装',Other:'另一套装'},names:{Example:{flower:'测试花',goblet:'测试杯'},Other:{flower:'另一朵花'}},characters:{Example:'测试角色'}};
function rows(options={}){
    const strings=['测试花','生之花','生命值','4,780','+20','攻击力+9.3%','暴击率+6.6%','元素充能效率+12.3%','暴击伤害+19.4%','测试套装：(4)'];
    return strings.map((text,i)=>({text,x:1400+(options.dx||0),y:100+i*38+(options.dy||0),width:250,height:28}));
}
const base=parser.parseArtifact(rows(),5,mappings,[],[{text:'替换'}]);
assert.equal(base.slot,'flower');assert.equal(base.main,'hp');assert.equal(base.equipped,null);
for(const dx of [-130,0,90])for(const dy of [-60,0,70])assert.equal(parser.signature(parser.parseArtifact(rows({dx,dy}),5,mappings)),parser.signature(base));
let modified=rows();modified[0].text='名字中生僻字漏识别';assert.equal(parser.parseArtifact(modified,5,mappings).name,'测试花');
modified=rows();modified[1].text='生之';assert.equal(parser.parseArtifact(modified,5,mappings).slot,'flower');
modified=rows();modified[0].text='测试杯';assert.throws(()=>parser.parseArtifact(modified,5,mappings),/slot/);
modified=rows();modified[9].text='另一套装：';assert.throws(()=>parser.parseArtifact(modified,5,mappings),/conflict|contradict/);
modified=rows();modified[0].text='未知';modified[1].text='未知';assert.throws(()=>parser.parseArtifact(modified,5,mappings));
assert.throws(()=>parser.parseArtifact(rows(),4,mappings),/Five-star/);
for(const broken of ['暴击率+6.6','暴击率+6,6%','暴击率+6.6%7','暴击率+-6.6%']){
    modified=rows();modified[6].text=broken;assert.throws(()=>parser.parseArtifact(modified,5,mappings),broken);
}
modified=rows();modified[5].text='固定内容';assert.throws(()=>parser.parseArtifact(modified,5,mappings));
modified=rows();modified[5].text='防御力+1,076';assert.equal(parser.parseArtifact(modified,5,mappings).substats[0].value,1076);
modified=rows();modified[5].text='防御力+1,07';assert.throws(()=>parser.parseArtifact(modified,5,mappings));
modified=rows();modified[6].text='.暴击率+6.6%·';assert.equal(parser.parseArtifact(modified,5,mappings).substats[1].value,6.6);
modified=rows();modified[4].text='+0';modified[8].text='暴击伤害+7.8%(待激活)';assert.equal(parser.parseArtifact(modified,5,mappings).substats[3].pending,true);
modified[4].text='+20';assert.throws(()=>parser.parseArtifact(modified,5,mappings),/Pending/);
const owned=parser.parseArtifact(rows(),5,mappings,[{text:'测试角色已装备',x:1500,y:910}],[]);
assert.equal(owned.ownerKnown,true);assert.equal(owned.equipped,'测试角色');
const unknown=parser.parseArtifact(rows(),5,mappings,[{text:'自定义名字已装备',x:1500,y:910}],[]);
assert.equal(unknown.ownerKnown,false);assert.equal(unknown.equipped,'自定义名字');
const description=parser.parseArtifact(rows(),5,mappings,[{text:'装备者处于后台时也能触发',x:1500,y:910}],[]);
assert.equal(description.equipped,null);
for(const filename of ['worker.js','vision.js','operations.js','equipment.js'])new Function(fs.readFileSync(path.join(root,'bgi',filename),'utf8'));
console.log('BGI parser: translated layouts, redundant anchors, contradictory identities, numeric units/grouping, pending stats and unknown ownership passed. No game input.');
