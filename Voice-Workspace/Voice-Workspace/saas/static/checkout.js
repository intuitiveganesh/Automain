const params=new URLSearchParams(location.search);
const sid=encodeURIComponent(params.get('space')), id=encodeURIComponent(params.get('order'));
const button=document.getElementById('start'), status=document.getElementById('state');
document.getElementById('back').href='/'+ '?space='+sid+'&billing=1';
button.onclick=async()=>{
    button.disabled=true;
    try{
        const res=await fetch('/api/spaces/'+sid+'/orders/'+id+'/checkout',{method:'POST',headers:{'X-Voice-Client':'web'}});
        if(!res.ok)throw Error('Could not prepare checkout. Check the order under Billing.');
        const options=await res.json();
        if(!options.key.startsWith('rzp_test_'))throw Error('Test mode required.');
        await new Promise((resolve,reject)=>{
            const tag=document.createElement('script');
            tag.src='https://checkout.razorpay.com/v1/checkout.js';
            tag.onload=resolve;tag.onerror=()=>reject(Error('Checkout unavailable.'));
            document.head.appendChild(tag);
        });
        new window.Razorpay({...options,name:'Your Brand pilot',handler:()=>{
            status.textContent='Awaiting verification. Return to Billing and refresh for the final status.';
        },modal:{ondismiss:()=>{button.disabled=false}}}).open();
    }catch(e){status.textContent=e.message;button.disabled=false}
};
