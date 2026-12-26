"""Public, local command line for Vouch."""
import argparse
import json
import sqlite3
import sys
from .project import Project
from .changes import difference


def summary(state):
    m=state['model']
    r=state['intake']
    return dict(project_id=state['project_id'],revision=state['rev'],action=state['action'],
                issues=r['issues'],warnings=m['warnings'] if m else r['warnings'],
                duplicates=len(r['duplicates']),sheets=len(r['documents']),
                elements=len(m['elements']) if m else None,frames=len(m['frames']) if m else None,
                quantities=m['totals'] if m else None,
                analysis=m['analysis']['status'] if m else None,
                difference=state['difference'],review_required=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Vouch • local engineering studies only')
    commands=parser.add_subparsers(dest='cmd',required=True)
    def add(name):
        sub=commands.add_parser(name)
        sub.add_argument('project')
        return sub
    add('new').add_argument('documents',nargs='+')
    add('history')
    show=add('show')
    show.add_argument('--rev',type=int)
    show.add_argument('--full',action='store_true')
    for op in ('preview','edit','set','restore','resolve','undo','redo'):
        sub=add(op)
        sub.add_argument('expected',type=int,help='Current revision number')
        if op!='preview':
            sub.add_argument('request_id',help='Reuse this ID for retries')
        if op not in ('undo','redo'):
            sub.add_argument('input',type={'set':json.loads,'resolve':json.loads,'restore':int}.get(op,str))
    diff=add('diff')
    diff.add_argument('left',type=int)
    diff.add_argument('right',type=int)
    export=add("export")
    export.add_argument("revision",type=int)
    export.add_argument("folder")
    export.add_argument("--study",type=argparse.FileType("r"))
    commands.add_parser('verify').add_argument('project',help='Package folder')
    args=parser.parse_args(argv)
    if args.cmd in ('export','verify'):
        from . import package
        if args.cmd=='verify':
            return package.verify(args.project)
        settings=json.load(args.study) if args.study else {}
        return package.export(Project(args.project),args.revision,args.folder,settings)
    p=Project(args.project)
    if args.cmd=='new':
        return summary(Project.create(args.project,args.documents).read())
    if args.cmd=='history':
        return p.history()
    if args.cmd=='show':
        state=p.read(args.rev)
        return state if args.full else summary(state)
    if args.cmd=='diff':
        return difference(p.read(args.left)['model'],p.read(args.right)['model'])
    if args.cmd=='preview':
        return summary(p.preview(args.expected,'edit',args.input))
    return summary(p.apply(args.expected,args.request_id,args.cmd,getattr(args,'input',None)))


if __name__=='__main__':
    try:
        print(json.dumps(main(),indent=2,allow_nan=False))
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(2)
