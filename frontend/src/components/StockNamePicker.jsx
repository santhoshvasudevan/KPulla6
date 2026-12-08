import {useEffect, useRef, useState} from 'react';
import {searchStocks} from '../api';

export default function StockNamePicker({value, selected, disabled, manual, onQueryChange, onSelect}) {
  const [results,setResults]=useState([]);
  const [status,setStatus]=useState('');
  const [active,setActive]=useState(-1);
  const [open,setOpen]=useState(false);
  const generation=useRef(0);
  useEffect(()=>{
    const gen=++generation.current;
    if(disabled || manual || selected || !value.trim()) {setResults([]);setStatus('');return;}
    let cancelled=false;
    const timer=setTimeout(()=>{
      setStatus('Searching…');
      searchStocks(value).then(data=>{
        if(cancelled || gen!==generation.current)return;
        setResults(data.results || []);setActive(-1);setOpen(true);
        setStatus(data.truncated?'More matches exist; refine your search.':data.results?.length?'':'No stored match. Try another name/ticker or use advanced manual entry.');
      }).catch(()=>{if(!cancelled && gen===generation.current){setResults([]);setStatus('Stock search unavailable. Retry the name or use advanced manual entry.');}});
    },150);
    return ()=>{cancelled=true;clearTimeout(timer);};
  },[value,selected,disabled,manual]);
  const pick=row=>{generation.current++;setOpen(false);setResults([]);setStatus('');onSelect(row);};
  return <div className="stock-name-picker">
    <label htmlFor="transaction-stock-name">Stock Name</label>
    <input id="transaction-stock-name" name="asset_symbol" type="text" role={manual || disabled?'textbox':'combobox'}
      aria-autocomplete={manual?undefined:'list'} aria-expanded={!manual && open && results.length>0}
      aria-controls="stock-name-results" aria-activedescendant={open && results[active] ? `stock-option-${results[active].asset_id}` : undefined} value={selected ? `${selected.company_name} (${selected.symbol})` : value}
      disabled={disabled} required onChange={e=>{generation.current++;setResults([]);setActive(-1);setStatus('');setOpen(true);onQueryChange(e.target.value);}}
      onKeyDown={e=>{
        if(e.key==='Escape'){setOpen(false);return;}
        if(e.key==='ArrowDown'){e.preventDefault();setActive(i=>Math.min(i+1,results.length-1));}
        if(e.key==='ArrowUp'){e.preventDefault();setActive(i=>Math.max(0,i-1));}
        if(e.key==='Enter' && open && active>=0 && results[active]){e.preventDefault();pick(results[active]);}
      }}/>
    {!disabled && !manual ? <p className="modal-form__hint">Type a company name (3+ characters) or an exact ticker, then choose its listing. The stored catalog is not a complete global directory.</p> : null}
    {!manual && open && results.length ? <ul role="listbox" id="stock-name-results" aria-label="Stored stocks">
      {results.map((r,i)=><li key={r.asset_id} id={`stock-option-${r.asset_id}`} role="option" aria-selected={i===active} onMouseDown={e=>e.preventDefault()} onClick={()=>pick(r)}>
        {r.company_name} ({r.symbol}) · {r.currency} · {r.listing || 'Listing not recorded'}
      </li>)}
    </ul> : null}
    {status ? <p role="status">{status}</p> : null}
    {selected ? <p>Selected {selected.symbol} · Quote currency {selected.currency} · {selected.listing || 'Listing not recorded'}</p> : null}
  </div>;
}
