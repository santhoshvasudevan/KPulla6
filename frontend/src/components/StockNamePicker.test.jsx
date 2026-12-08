import {act,fireEvent,render,screen} from '@testing-library/react';
import {describe,it,expect,vi} from 'vitest';
import {useState} from 'react';
import * as api from '../api';
import StockNamePicker from './StockNamePicker';
vi.mock('../api',()=>({searchStocks:vi.fn()}));
function Form(){const [value,setValue]=useState('');const [selected,setSelected]=useState(null);return <StockNamePicker value={value} selected={selected} onQueryChange={v=>{setValue(v);setSelected(null);}} onSelect={r=>{setValue(r.symbol);setSelected(r);}}/>;}
describe('Stock Name',()=>{
 it('requires explicit selection and displays identity and quote currency',async()=>{
  api.searchStocks.mockResolvedValue({results:[{asset_id:1,symbol:'U',company_name:'Unity Software',currency:'USD',listing:'NYSE:U'}]});
  render(<Form/>);
  fireEvent.change(screen.getByRole('combobox',{name:'Stock Name'}),{target:{value:'Uni'}});
  const option=await screen.findByRole('option',{name:'Unity Software (U) · USD · NYSE:U'});
  expect(screen.queryByText(/Selected U/)).not.toBeInTheDocument();
  fireEvent.click(option);
  expect(screen.getByText('Selected U · Quote currency USD · NYSE:U')).toBeInTheDocument();
 });
 it('ignores a stale response after changing the query',async()=>{
  let old;api.searchStocks.mockImplementationOnce(()=>new Promise(r=>{old=r;})).mockResolvedValueOnce({results:[]});
  render(<Form/>);
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'Old'}});
  await screen.findByText('Searching…');
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'New'}});
  await screen.findByText(/No stored match/);
  await act(async()=>old({results:[{asset_id:2,symbol:'OLD',company_name:'Old issuer',currency:'USD'}]}));
  expect(screen.queryByRole('option')).not.toBeInTheDocument();
 });
 it('removes old suggestions immediately while a new query is debouncing',async()=>{
  api.searchStocks.mockResolvedValue({results:[{asset_id:1,symbol:'U',company_name:'Unity Software',currency:'USD',listing:'NYSE:U'}]});
  render(<Form/>);
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'Uni'}});
  await screen.findByRole('option');
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'New'}});
  expect(screen.queryByRole('option')).not.toBeInTheDocument();
 });

});
