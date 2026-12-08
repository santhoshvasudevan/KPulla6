import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {describe, it, expect, vi} from 'vitest';
import * as api from '../../api';
import PendingRedemptionReview from './PendingRedemptionReview';
vi.mock('../../api', () => ({previewPendingMfRedemptionReceipt:vi.fn(),receivePendingMfRedemption:vi.fn(),previewPendingMfRedemptionVerification:vi.fn(),verifyPendingMfRedemption:vi.fn(),correctPendingMfRedemption:vi.fn()}));
const pending={id:1,scheme_name:'Fund',folio_number:'007',units:'4',execution_date:'2026-03-15',settlement:'AWAITING',statement_net_receivable:'44',revision:1};
describe('pending redemption review',()=>{
 it('previews and confirms one actual receipt and retains server errors', async()=>{
  const done=vi.fn();
  api.previewPendingMfRedemptionReceipt.mockResolvedValue({ready:true,revision:1});
  api.receivePendingMfRedemption.mockRejectedValueOnce(new Error('Cash changed')).mockResolvedValueOnce({});
  render(<PendingRedemptionReview pending={pending} onCompleted={done}/>);
  fireEvent.change(screen.getByLabelText('Actual redemption receipt'),{target:{value:'44'}});
  fireEvent.change(screen.getByLabelText('Redemption receipt date'),{target:{value:'2026-03-18'}});
  fireEvent.click(screen.getByRole('button',{name:'Preview receipt'}));
  fireEvent.click(await screen.findByRole('button',{name:'Confirm receipt'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Cash changed');
  expect(done).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'Preview receipt'}));
  fireEvent.click(await screen.findByRole('button',{name:'Confirm receipt'}));
  await waitFor(()=>expect(done).toHaveBeenCalledOnce());
  expect(api.receivePendingMfRedemption.mock.calls[0][1].client_request_id).toBe(api.receivePendingMfRedemption.mock.calls[1][1].client_request_id);
 });
 it('invalidates a preview when receipt inputs change',async()=>{
  api.previewPendingMfRedemptionReceipt.mockResolvedValue({ready:true,revision:1});
  render(<PendingRedemptionReview pending={pending}/>);
  fireEvent.change(screen.getByLabelText('Actual redemption receipt'),{target:{value:'44'}});
  fireEvent.change(screen.getByLabelText('Redemption receipt date'),{target:{value:'2026-03-18'}});
  fireEvent.click(screen.getByRole('button',{name:'Preview receipt'}));
  await screen.findByRole('button',{name:'Confirm receipt'});
  fireEvent.change(screen.getByLabelText('Actual redemption receipt'),{target:{value:'45'}});
  expect(screen.queryByRole('button',{name:'Confirm receipt'})).not.toBeInTheDocument();
 });
});
